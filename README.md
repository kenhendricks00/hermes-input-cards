# Input Cards for Hermes Agent

![Input Cards](docs/banner.png)

A safe way for your [Hermes Agent](https://github.com/NousResearch/hermes-agent)
to ask you for an API key or token. Instead of asking you to paste the key into
chat, the agent opens Hermes's own masked secret prompt, Hermes saves what you
type to the profile `.env`, and the model only learns whether it was saved.
Around that prompt the agent shows inline cards in the style of Grok Bot's
Secrets card:

- a **waiting card** with a key icon, a bold label, a short description, an
  optional "Where to find it" link, the variable name and the footer "Stored
  securely, never shown to your Bot"
- a collapsed **Saved** pill, "Secrets Saved · API key", that expands to "Saved
  securely and kept private"
- a **Skipped** pill if you cancel or the prompt times out

The cards are status only. They have no input field of their own: an inline
card can only send chat messages back to the agent, so typing a secret into one
would put it in the chat. The typing happens in Hermes's masked prompt.

| Waiting | Saved | Saved, expanded | Skipped |
| --- | --- | --- | --- |
| ![Waiting card](docs/waiting.png) | ![Saved pill](docs/saved.png) | ![Saved pill expanded](docs/saved-expanded.png) | ![Skipped pill](docs/skipped.png) |

## Install

```bash
hermes plugins install kenhendricks00/hermes-input-cards --enable
```

This is a [Portable Agent Plugins v1](https://agent-plugins.org/specification)
package with one skill, `input-cards:input-cards`, and one stdlib Python script.
Start a new session after installing so the skill shows up.

## Usage

Ask for something that needs a key:

> Set up OpenWeather so you can check the forecast for me.

The agent runs three steps.

1. **Request.** It writes a temporary request skill and the waiting card:

   ```bash
   python skills/input-cards/scripts/input_card.py request OPENWEATHER_API_KEY --label "API key" \
     --desc "Paste your OpenWeather API key. It's saved securely and never shows up in chat." \
     --help-url https://home.openweathermap.org/api_keys -o key-waiting.html
   ```

   and shows the card:

   ```
   ::preview{file="key-waiting.html"}
   ```

2. **Prompt.** It calls `skill_view` on the request skill. The skill's
   frontmatter declares `OPENWEATHER_API_KEY` in `required_environment_variables`,
   so Hermes opens its masked secret prompt, saves your answer with its own
   secure `.env` writer, and tells the model only whether the variable is still
   missing.

3. **Finish.** It removes the request skill and renders the result:

   ```bash
   python skills/input-cards/scripts/input_card.py finish OPENWEATHER_API_KEY --label "API key" -o key-done.html
   ```

   ```
   ::preview{file="key-done.html" height="120"}
   ```

`input_card.py status NAME` reports whether a variable is set, never its value.
If the variable already exists, `request` refuses and the agent asks you before
replacing it (Hermes only prompts for missing values, so you remove the old one
from the profile `.env` or Settings first).

This flow was tested once end to end in Hermes Desktop on 2026-11-26 with a
dummy value: the request, the masked prompt from `skill_view`, the `.env` write,
`finish`, the Saved card, and removal of the request skill. It depends on
Hermes behavior (prompting for `required_environment_variables` on
`skill_view`) that the plugin does not control.

## Where the prompt appears

The masked prompt works where Hermes can show a secret dialog to the person
driving the turn: Hermes Desktop, the web app and the terminal UI. Messaging
surfaces such as Discord, Telegram or SMS can't show it; there `skill_view`
returns a note that secure entry isn't available. The skill then tells the
agent to ask you to add the value in Hermes Settings or the profile `.env` on
the host, and to run `finish` to show the result.

## Safety

The skill tells the agent:

- **Never ask for a secret in chat,** and never put one in a card, a file, a
  command line or a reply. If you paste one into chat anyway, it won't repeat
  it and suggests you rotate it, since it is now in the chat history.
- **Never read a secret back:** no printing the profile env file or echoing the
  variable. Use `status`, which reports presence only.
- **Collect only what the task needs,** under a clear UPPER_SNAKE_CASE name.
- **Website logins are out of scope.** Use `browser_vault` for those.

These are instructions to the model. Hermes's masked prompt keeps the value out
of the chat and the model context; the plugin cannot stop an agent that ignores
the skill from reading `.env` with other tools.

## What this plugin does and touches

- **Files.** `request` writes a temporary skill to
  `$HERMES_HOME/skills/input-card-requests/input-card-<name>/SKILL.md` and
  `finish` removes it (and the folder, once no request is pending). Both write
  one card HTML file to the path given. The script reads the profile `.env` only
  to check whether a name has a non-empty value.
- **Where the value goes.** Hermes itself, not this plugin, writes the value to
  the profile `.env` in plain text, like any other `.env` entry. That keeps it
  out of chat and model context, but it is not a boundary against code or tools
  that read `.env`.
- **Output.** Every command prints one JSON object. No command prints, logs or
  writes a secret value. `status` and `finish` report presence only.
- **Environment.** A name counts as set when the profile `.env` has a non-empty
  line for it, or, with no such line, when it is already exported in the
  process environment. This matches how Hermes decides whether to prompt.
- **Blocked names.** Names that change how Hermes, Python or the shell run
  (`PATH`, `HOME`, `HERMES_*`, `PYTHON*`, `LD_*`, `NODE_*`, `GIT_*`, `SSH_*` and
  similar) are refused.
- **Network.** None. The script uses only the Python standard library.
- **Card messages.** The card's only frame message is the standard
  `hermes-inline-preview-size` height report, so the collapsed pill leaves no
  gap. Outside a Hermes preview nothing is sent. Cards have no buttons that
  send prompts and no input fields.

## Develop

```bash
git clone https://github.com/kenhendricks00/hermes-input-cards
cd hermes-input-cards
python -m unittest discover -s tests -v
hermes plugins validate .
```

The unit tests point `HERMES_HOME` at a temporary directory and check name
validation, blocked names, text limits, https-only help links, escaping, the
request skill frontmatter, presence-only output and that no command ever prints
a value placed in the test `.env`.

`tests/browser_check.py` drives a local headless Edge through Playwright (no
remote browser, all non-local requests blocked): it checks the cards have no
input elements, the hover-only expand control, expand and collapse, a 360px
width, light theme contrast, and regenerates the screenshots in `docs/`.
`tests/make_assets.py` rebuilds the icon PNGs and the banner.

```bash
PYTHONPATH= uv run --no-project --with playwright python tests/browser_check.py
```

## More cards

Each works on its own; together they bring Grok Bot style inline cards to Hermes.

- [Order Cards](https://github.com/kenhendricks00/hermes-order-cards): approve checkouts before anything is bought.
- [Send Cards](https://github.com/kenhendricks00/hermes-send-cards): read and edit every message before it is sent.
- [Weather Cards](https://github.com/kenhendricks00/hermes-weather-cards): real forecasts you can read at a glance.
- Input Cards (this plugin): give your agent an API key through Hermes's secure prompt.
- [Hermes Pages](https://github.com/kenhendricks00/hermes-pages-plugin): turn useful answers into clean, shareable pages.
- [Places Cards](https://github.com/kenhendricks00/hermes-places-cards): nearby places with honest source data.

## License

MIT, see [LICENSE](LICENSE).
