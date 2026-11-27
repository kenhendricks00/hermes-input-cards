---
name: input-cards
description: "Use when a task needs an API key, token or other secret that is not a website login. Collect it with Hermes's native masked prompt (never in chat) and show Grok-style Secrets cards: a waiting card, then a collapsed 'Saved' or 'Skipped' pill."
license: MIT
metadata:
  version: "1.0.0"
  author: Kenneth Hendricks
  tags: "secrets, api keys, tokens, env, credentials, input, widget"
---

# Input Cards

A safe way to ask the user for an API key, token or other secret. The user types it
into Hermes's own masked secret prompt, Hermes saves it to the profile `.env`, and the
model only learns whether it was saved. Around that prompt you show inline cards in
the style of Grok Bot's Secrets card.

Logins and passwords for websites are out of scope: use `browser_vault`
(`save_login` / `fill`) for those.

## Hard rules

- Never ask the user to paste a secret into chat, and never put a secret in a card,
  a file you write, a command line, or your reply. If the user pastes one into chat
  anyway, don't repeat it; tell them it is now in the chat history and suggest they
  rotate it.
- Never read the secret back: don't print the profile env file, echo the variable, or print it from code.
  Use `input_card.py status NAME`, which reports presence only.
- Collect only what the task needs, under a clear UPPER_SNAKE_CASE name
  (for example `OPENWEATHER_API_KEY`).

## Flow

Script: `scripts/input_card.py` (stdlib Python, no network). Every command prints one
JSON object and never prints a value. Write cards somewhere temporary, such as your
scratch directory.

1. **Request.**
   ```
   python scripts/input_card.py request OPENWEATHER_API_KEY --label "API key" \
     --desc "Paste your OpenWeather API key. It's saved securely and never shows up in chat." \
     --help-url https://home.openweathermap.org/api_keys -o <scratch>/key-waiting.html
   ```
   It writes a temporary request skill and the waiting card, and returns
   `{"skill": "input-card-openweather-api-key", "card": "..."}`.
   If it returns `already_set: true`, the value exists. Tell the user and ask before
   replacing it (Hermes only prompts for missing values; they remove the old value in
   the profile `.env` or Settings first, then you request again).
2. **Show the waiting card** in your message on its own line:
   `::preview{file="<card path>"}`
3. **Open the secure prompt:** call `skill_view(name="<skill>")`. Hermes opens its
   masked prompt for that variable and waits up to about two minutes. The tool result
   shows only whether the variable is still missing.
4. **Finish** (always, even if the user cancelled):
   ```
   python scripts/input_card.py finish OPENWEATHER_API_KEY --label "API key" -o <scratch>/key-done.html
   ```
   It deletes the temporary request skill, checks presence and renders a collapsed
   pill: "Secrets Saved · API key" or "Secrets Skipped · API key". Show it with
   `::preview{file="<card path>" height="120"}` and continue the task if it was saved.

## Where the prompt appears

The masked prompt works where Hermes can show a secret dialog to the person driving
the turn: Hermes Desktop, the web app and the terminal UI. Messaging surfaces such as
Discord, Telegram or SMS can't show one; there `skill_view` returns a note that secure
entry isn't available. Tell the user to add the value in Hermes Settings or the
profile `.env` on the host, then run `finish` to show the result.

## Cards

- **Waiting:** key icon and "Secrets", the label, a short description (optional
  "Where to find it" link), the variable name, a locked field reading "Enter it in
  Hermes's secure prompt", and the footer "Stored securely, never shown to your Bot"
  with a Waiting pill. The card has no input of its own: an inline card can only send
  chat messages, so typing a secret there would expose it.
- **Saved / Skipped:** a one-line pill that expands to "Saved securely and kept
  private" (or "Nothing was saved"). The expand control appears on hover with a
  mouse and stays visible on touch screens.

The card reports its real height to the Hermes inline preview frame with the standard
`hermes-inline-preview-size` message so the collapsed pill leaves no gap; outside a
Hermes preview nothing is sent.
