"""Offline tests for Input Cards. Standard library only.

Every test runs with HERMES_HOME pointed at a temporary directory and with the test variable names
removed from os.environ, because is_set() also counts a variable exported in the process environment.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'skills/input-cards/scripts/input_card.py'
spec = importlib.util.spec_from_file_location('input_card', SCRIPT)
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)

NAME = 'DEMO_INPUT_CARDS_KEY'
SENTINEL = 'sk-SENTINEL-do-not-print-7f3a9c'
EVIL = '<script>alert(1)</script>'


def parse_frontmatter(text):
    """Tiny parser for exactly the frontmatter shape input_card.py writes. Quoted scalars are JSON."""
    assert text.startswith('---\n'), text[:20]
    fm = text.split('---\n', 2)[1]
    out, env = {}, None
    for line in fm.splitlines():
        if line == 'required_environment_variables:':
            env = []
            out['required_environment_variables'] = env
        elif line.startswith('  - '):
            k, v = line[4:].split(': ', 1)
            env.append({k: v})
        elif line.startswith('    '):
            k, v = line[4:].split(': ', 1)
            env[-1][k] = json.loads(v)
        else:
            k, v = line.split(': ', 1)
            out[k] = json.loads(v) if v.startswith('"') else v
    return out


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ic-test-')
        self.home = Path(self.tmp.name) / 'hermes'
        self.home.mkdir()
        self.out = Path(self.tmp.name) / 'out'
        env = {k: v for k, v in os.environ.items() if k not in (NAME, 'OTHER_INPUT_KEY')}
        env['HERMES_HOME'] = str(self.home)
        self.env = patch.dict(os.environ, env, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_main(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ic.main(list(argv))
        text = buf.getvalue()
        return code, json.loads(text), text

    def write_env(self, text):
        (self.home / '.env').write_text(text, encoding='utf-8')


class NameTests(unittest.TestCase):
    def test_valid_names(self):
        for n in ('OPENWEATHER_API_KEY', 'AB', 'X1', 'GITHUB_TOKEN_2'):
            self.assertEqual(ic.check_name(n), n)

    def test_bad_shapes(self):
        for n in ('', 'A', 'lower_key', 'Mixed_Key', '1ABC', '_ABC', 'A-B', 'A B', 'A' * 65, 'KEY\n', 'KÉY', None, 5):
            with self.assertRaises(ic.InputCardError, msg=repr(n)):
                ic.check_name(n)

    def test_blocked_names_and_prefixes(self):
        for n in sorted(ic.BLOCKED_NAMES):
            with self.assertRaises(ic.InputCardError, msg=n):
                ic.check_name(n)
        for n in ('HERMES_HOME', 'HERMES_ANYTHING', 'PYTHONPATH', 'PYTHONSTARTUP', 'LD_PRELOAD', 'DYLD_INSERT_LIBRARIES',
                  'NODE_OPTIONS', 'UV_INDEX_URL', 'PIP_INDEX_URL', 'GIT_SSH_COMMAND', 'SSH_AUTH_SOCK', 'BROWSER_CDP_URL'):
            with self.assertRaises(ic.InputCardError, msg=n):
                ic.check_name(n)


class TextTests(unittest.TestCase):
    def test_length_limit(self):
        self.assertEqual(len(ic.clean_text('a' * ic.MAX_TEXT, 'x')), ic.MAX_TEXT)
        with self.assertRaises(ic.InputCardError):
            ic.clean_text('a' * (ic.MAX_TEXT + 1), 'x')

    def test_required_and_whitespace(self):
        with self.assertRaises(ic.InputCardError):
            ic.clean_text('   \n ', 'label', required=True)
        self.assertEqual(ic.clean_text(' API\n\tkey  ', 'label'), 'API key')

    def test_control_characters_dropped(self):
        self.assertEqual(ic.clean_text('A\x00P\x07I\x7f key\u200b', 'label'), 'API key')

    def test_help_url_https_only(self):
        self.assertEqual(ic.check_url(''), '')
        self.assertEqual(ic.check_url('https://example.com/keys?a=1'), 'https://example.com/keys?a=1')
        for bad in ('http://example.com', 'javascript:alert(1)', 'ftp://x', 'https://', 'https://a b',
                    'https://x"onmouseover="1', "https://x'y", 'https://x<y', 'data:text/html,hi', '//example.com'):
            with self.assertRaises(ic.InputCardError, msg=bad):
                ic.check_url(bad)


class RenderTests(unittest.TestCase):
    def all_cards(self, label='API key', desc=''):
        return [ic.render(s, NAME, label, desc, 'https://example.com/keys') for s in ('waiting', 'saved', 'skipped')]

    def test_label_and_desc_escaped(self):
        for page in self.all_cards(EVIL, EVIL + ' & <b>bold</b>'):
            self.assertNotIn('<script>alert', page)
            self.assertNotIn('<b>bold</b>', page)
            self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)

    def test_exactly_one_post_message_with_size_type(self):
        for page in self.all_cards():
            self.assertEqual(page.count('postMessage('), 1, page)
            self.assertIn("parent.postMessage({type:'hermes-inline-preview-size'", page)
            self.assertNotIn('hermes.send', page)
            self.assertNotIn('data-hermes-send', page)

    def test_no_input_elements(self):
        for page in self.all_cards():
            for tag in ('<form', '<input', '<textarea', '<select', '<button', 'contenteditable'):
                self.assertNotIn(tag, page.lower())

    def test_waiting_card_content(self):
        page = ic.render('waiting', NAME, 'API key', 'Find it in your dashboard.', 'https://example.com/keys')
        for text in ('Secrets', 'API key', 'Find it in your dashboard.', NAME, "Enter it in Hermes's secure prompt",
                     'Stored securely, never shown to your Bot', 'Waiting', 'href="https://example.com/keys"'):
            self.assertIn(text, page)

    def test_pills(self):
        saved = ic.render('saved', NAME, 'API key')
        skipped = ic.render('skipped', NAME, 'API key')
        self.assertIn('Saved \u00b7 API key', saved)
        self.assertIn('Saved securely and kept private', saved)
        self.assertIn('Skipped \u00b7 API key', skipped)
        self.assertIn('Nothing was saved', skipped)
        self.assertTrue(saved.lstrip().startswith('<style>') and '<details class="ic-card"' in saved)

    def test_bad_state(self):
        with self.assertRaises(ic.InputCardError):
            ic.render('done', NAME, 'API key')


class RequestTests(Isolated):
    def skill_file(self, name=NAME):
        return self.home / 'skills' / ic.REQUEST_DIR / ic.slug(name) / 'SKILL.md'

    def test_request_writes_parseable_frontmatter(self):
        label = 'Key "prod": main\nline two'
        code, res, _ = self.run_main('request', NAME, '--label', label, '--desc', 'Use the "live" key: not test.',
                                     '--help-url', 'https://example.com/keys', '--for', 'weather: lookups',
                                     '-o', str(self.out / 'w.html'))
        self.assertEqual(code, 0, res)
        self.assertEqual(res['skill'], 'input-card-demo-input-cards-key')
        text = self.skill_file().read_text(encoding='utf-8')
        fm = parse_frontmatter(text)
        self.assertEqual(fm['name'], res['skill'])
        self.assertIn('Key "prod": main line two', fm['description'])
        self.assertEqual(fm['required_environment_variables'], [{
            'name': NAME, 'prompt': 'Use the "live" key: not test.',
            'help': 'https://example.com/keys', 'required_for': 'weather: lookups'}])
        self.assertTrue(Path(res['card']).is_file())
        self.assertIn('data-state="waiting"', Path(res['card']).read_text(encoding='utf-8'))

    def test_frontmatter_with_yaml_if_available(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML not installed')
        self.run_main('request', NAME, '--label', 'A: "b"\n- c #d', '-o', str(self.out / 'w.html'))
        fm = yaml.safe_load(self.skill_file().read_text(encoding='utf-8').split('---\n', 2)[1])
        env = fm['required_environment_variables'][0]
        self.assertEqual(env['name'], NAME)
        self.assertEqual(env['prompt'], 'Paste your A: "b" - c #d here. It\'s saved securely and never shows up in chat.')

    def test_default_prompt(self):
        self.run_main('request', NAME, '--label', 'API key', '-o', str(self.out / 'w.html'))
        env = parse_frontmatter(self.skill_file().read_text(encoding='utf-8'))['required_environment_variables'][0]
        self.assertEqual(set(env), {'name', 'prompt'})
        self.assertIn('API key', env['prompt'])

    def test_request_refuses_when_already_set_and_never_prints_value(self):
        self.write_env(f'OTHER=1\n{NAME}="{SENTINEL}"\n')
        code, res, text = self.run_main('request', NAME, '--label', 'API key', '-o', str(self.out / 'w.html'))
        self.assertEqual(code, 1)
        self.assertTrue(res['already_set'])
        self.assertNotIn(SENTINEL, text)
        self.assertFalse(self.skill_file().exists())
        self.assertFalse((self.out / 'w.html').exists())

    def test_request_refuses_when_in_process_env(self):
        os.environ[NAME] = SENTINEL
        code, res, text = self.run_main('request', NAME, '--label', 'API key', '-o', str(self.out / 'w.html'))
        self.assertEqual(code, 1)
        self.assertTrue(res['already_set'])
        self.assertNotIn(SENTINEL, text)

    def test_empty_env_line_counts_as_missing(self):
        self.write_env(f'{NAME}=\n')
        os.environ[NAME] = SENTINEL  # the .env line decides, as in Hermes
        self.assertFalse(ic.is_set(NAME, self.home))

    def test_request_rejects_bad_input_without_writing(self):
        for argv in (('request', 'PATH', '--label', 'x'), ('request', NAME, '--label', ' '),
                     ('request', NAME, '--label', 'x', '--help-url', 'http://e.com'),
                     ('request', NAME, '--label', 'x' * 300)):
            code, res, _ = self.run_main(*argv, '-o', str(self.out / 'w.html'))
            self.assertEqual(code, 2, argv)
            self.assertFalse(res['ok'])
        self.assertFalse((self.home / 'skills').exists())


class FinishTests(Isolated):
    def request(self, name=NAME):
        code, res, _ = self.run_main('request', name, '--label', 'API key', '-o', str(self.out / f'{name}-w.html'))
        self.assertEqual(code, 0, res)
        return self.home / 'skills' / ic.REQUEST_DIR / res['skill']

    def test_finish_saved(self):
        d = self.request()
        self.write_env(f'{NAME}={SENTINEL}\n')
        code, res, text = self.run_main('finish', NAME, '--label', 'API key', '-o', str(self.out / 'd.html'))
        self.assertEqual(code, 0)
        self.assertTrue(res['saved'] and res['request_removed'])
        self.assertFalse(d.exists())
        self.assertFalse((self.home / 'skills' / ic.REQUEST_DIR).exists())
        self.assertNotIn(SENTINEL, text)
        page = Path(res['card']).read_text(encoding='utf-8')
        self.assertIn('data-state="saved"', page)
        self.assertNotIn(SENTINEL, page)

    def test_finish_skipped_keeps_other_requests(self):
        self.request()
        other = self.request('OTHER_INPUT_KEY')
        code, res, _ = self.run_main('finish', NAME, '--label', 'API key', '-o', str(self.out / 'd.html'))
        self.assertEqual(code, 0)
        self.assertFalse(res['saved'])
        self.assertTrue(res['request_removed'])
        self.assertIn('data-state="skipped"', Path(res['card']).read_text(encoding='utf-8'))
        self.assertTrue(other.exists())

    def test_finish_without_request(self):
        code, res, _ = self.run_main('finish', NAME, '--label', 'API key', '-o', str(self.out / 'd.html'))
        self.assertEqual(code, 0)
        self.assertFalse(res['request_removed'])

    def test_finish_bad_label_keeps_request(self):
        d = self.request()
        code, res, _ = self.run_main('finish', NAME, '--label', ' ', '-o', str(self.out / 'd.html'))
        self.assertEqual(code, 2)
        self.assertTrue(d.exists())

    def test_last_assignment_wins(self):
        self.write_env(f'{NAME}={SENTINEL}\n{NAME}=\n')
        self.assertFalse(ic.is_set(NAME, self.home))
        self.write_env(f'{NAME}=\nexport {NAME} = "{SENTINEL}"\n')
        self.assertTrue(ic.is_set(NAME, self.home))
        self.write_env(f"{NAME}=''\n")
        self.assertFalse(ic.is_set(NAME, self.home))


class StatusTests(Isolated):
    def test_status_presence_only(self):
        code, res, _ = self.run_main('status', NAME)
        self.assertEqual((code, res), (0, {'ok': True, 'name': NAME, 'set': False}))
        self.write_env(f'{NAME}={SENTINEL}\n')
        code, res, text = self.run_main('status', NAME)
        self.assertEqual(res, {'ok': True, 'name': NAME, 'set': True})
        self.assertNotIn(SENTINEL, text)

    def test_cli_subprocess_never_prints_value(self):
        self.write_env(f'{NAME}={SENTINEL}\nOTHER_INPUT_KEY={SENTINEL}\n')
        env = dict(os.environ, HERMES_HOME=str(self.home), PYTHONIOENCODING='utf-8')
        runs = [
            ['status', NAME], ['request', NAME, '--label', 'API key'], ['finish', NAME, '--label', 'API key'],
            ['request', 'NEW_INPUT_KEY', '--label', 'API key'], ['finish', 'NEW_INPUT_KEY', '--label', 'API key'],
            ['render', '--state', 'saved', '--name', NAME, '--label', 'API key'], ['status', 'PATH'],
        ]
        for argv in runs:
            p = subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=str(self.out.parent), env=env,
                               capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn(SENTINEL, p.stdout + p.stderr, argv)
            json.loads(p.stdout)
        for f in Path(self.tmp.name).rglob('*'):
            if f.is_file() and f.name != '.env':
                self.assertNotIn(SENTINEL, f.read_text(encoding='utf-8', errors='replace'), f)


class DocsTests(unittest.TestCase):
    def test_skill_frontmatter_and_plugin(self):
        skill = (ROOT / 'skills/input-cards/SKILL.md').read_text(encoding='utf-8')
        self.assertTrue(skill.startswith('---\nname: input-cards\n'))
        plugin = json.loads((ROOT / 'plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(plugin['name'], 'input-cards')
        self.assertRegex(plugin['version'], r'^\d+\.\d+\.\d+$')
        self.assertIn(plugin['version'], skill)

    def test_skill_frontmatter_is_valid_yaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML not installed')
        text = (ROOT / 'skills/input-cards/SKILL.md').read_text(encoding='utf-8')
        fm = yaml.safe_load(text.split('---\n', 2)[1])
        self.assertEqual(fm['name'], 'input-cards')
        self.assertTrue(fm['description'].startswith('Use when'))

    def test_no_em_dashes(self):
        for f in [ROOT / 'README.md', ROOT / 'skills/input-cards/SKILL.md', SCRIPT]:
            if f.exists():
                self.assertNotIn('\u2014', f.read_text(encoding='utf-8'), f)


class SendCardsParityTests(unittest.TestCase):
    """Completed pills use the same geometry and hover rules as Send Cards."""
    def test_pill_matches_send_cards(self):
        css = ic.CSS
        for rule in ('gap:10px;padding:16px 20px', '.mn{font-weight:600;font-size:16px', '.body{padding:4px 22px 20px}',
                     '.ic-oi{width:28px;height:28px;border-radius:8px', '>summary .tg:hover{background:',
                     '@media(hover:hover) and (pointer:fine){.tg{opacity:0}'):
            self.assertIn(rule, css)
        # Card hover reveals the bare toggle; only the toggle itself gets the circle.
        self.assertNotIn('summary:hover .tg', css)


if __name__ == '__main__':
    unittest.main()
