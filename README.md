# Rex AI Command Search

Describe a task in Rex and pick a suggested shell command or Rex action. For example, “what’s listening on port 3000?” might suggest `lsof -nP -iTCP:3000 -sTCP:LISTEN` on macOS. You see the command and its explanation before choosing it. The plugin never presses Return for you.

## Install

You need [Rex](https://www.superlogical.com/rex/docs), Python 3.9 or newer, and an OpenAI Platform API key with access to a Responses API model that supports structured output.

On macOS or Linux:

```sh
config="${XDG_CONFIG_HOME:-$HOME/.config}/rex"
mkdir -p "$config/plugins"
git clone https://github.com/lorasis/rex-ai-commands.git "$config/plugins/rex-ai-commands"
```

On Windows, clone this repository into `%APPDATA%\rex\plugins\rex-ai-commands`. On a Mac, run `sh build-mac-helper.sh` from the cloned directory if you want Keychain storage. The build requires the Swift command-line tools. The resulting executable is locally signed, not notarized.

Add the following to Rex’s existing `init.lua`:

```lua
require("plugins.rex-ai-commands").setup()
```

Run `rex config check` and then `rex config reload`. Open **AI Command Search: Settings…** in Rex’s command palette and select **Add or replace managed key…**. Enter the key in the private desktop dialog, **not** in the Rex palette. Use **Test current credential** to check authentication without making a model request.

If Rex is not on your Mac’s `PATH`, its bundled CLI is at `/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex`.

### Optional: stage commands at a local zsh prompt

Add this line to your `.zshrc`, then open a new Rex pane:

```zsh
source "${XDG_CONFIG_HOME:-$HOME/.config}/rex/plugins/rex-ai-commands/stage.zsh"
```

Without the hook, local suggestions remain previews. A remote Rex server does not need the plugin, the hook, or an API key.

## Using search

Open **AI Command Search…** or use the keyboard shortcut. Enter a question, submit it, and select a result.

- **Local zsh:** The hook inserts the selected command only if the original pane still has the same empty prompt. Review or edit it before pressing Return. Busy prompts, changed panes, and unsupported shells stay in preview.
- **Routed session:** **Paste into remote pane (no Return)** sends a single line to the original pane. Use this only while looking at that pane's shell prompt. The plugin checks the session's focused pane, terminal screen and foreground process; it can't tell whether you've switched clients or the shell is waiting for a response inside a script. Such a script can consume pasted input without Return. At a prompt, existing input can become part of the command. Review the *whole line* before running it.
- **Rex actions:** The plugin checks public action names against the invoking client’s catalog. These commands refer to your local client and executable, so they stay in preview in a remote shell. Running a local client action may require Remote Control. The plugin does not enable it.

## Credentials and privacy

| Desktop | Managed storage | Requirements |
| --- | --- | --- |
| macOS | Login Keychain, accessed by the dedicated `rex-ai-openai` executable | Build the helper once; rebuilding it may require new approval |
| Linux | Secret Service desktop keyring | Python with Tk, `secret-tool`, and an unlocked graphical keyring |
| Windows | Windows Credential Manager | Python with Tk and a graphical desktop |

Settings can change the model, test the current credential, replace a key, or remove the managed key after local confirmation. `OPENAI_API_KEY` in the **Rex server’s** environment takes precedence over a stored key. There is no plaintext fallback. The private credential dialog opens on the computer running the Rex configuration.

Search sends the submitted question, fixed instructions, and public Rex action names to OpenAI with `store: false`. It does not upload terminal output, history, clipboard contents, local action definitions, or working files. Rex can show its native prompts on multiple connected clients, so do not put secrets in a search question.

## Configuration

Pass options to the same `setup` call, for example:

```lua
require("plugins.rex-ai-commands").setup{
  key = "ctrl+shift+j",
  model = "gpt-4.1-mini",
}
```

| Option | Behavior |
| --- | --- |
| `key` | Default: `shift+cmd+j` on macOS/Linux, `ctrl+shift+j` on Windows. Set `false` for palette only. App-level shortcut overrides take precedence. |
| `model` | Default: `gpt-4.1-mini`. A model selected in Settings overrides the Lua default. |
| `python` | Python executable. Defaults to `python3` on macOS/Linux or `python` on Windows. Use an absolute path if Rex cannot find it. |
| `dir` | Plugin directory, if installed outside the standard `rex/plugins/rex-ai-commands` location. |
| `rex_path` | Absolute Rex executable path to use in suggested Rex commands. |
| `keychain` | Compatibility with the older macOS `rex-ai-commands` Keychain item. With `keychain = true`, Settings can import it into the managed store. Import does not delete the old item. |

## Development

From the project directory:

```sh
python3 -B -m unittest discover -s tests -v
lua tests/picker.lua "$PWD"
python3 -B tests/rex_smoke.py
```

The final command requires Rex and zsh on a Unix host. It creates a disposable Rex server, uses mock OpenAI responses, and verifies that selecting a command and executing it are separate events. The Linux desktop integration check is in `tests/linux_desktop.py`. Windows Credential Manager support has contract tests but has not been verified on a live Windows desktop.

To uninstall, remove the managed key in Settings first if you no longer need it. Remove the plugin’s `setup` line and optional zsh `source` line, reload Rex, and open a new shell. Removing the plugin does not revoke your OpenAI key.

This is an independent integration. The public action names in `mac-actions.txt` come from the [Superlogical Rex Mac action reference](https://www.superlogical.com/rex/docs/reference/mac-actions). See also [Rex custom UI](https://www.superlogical.com/rex/docs/customize/custom-ui) and the [OpenAI Responses API](https://platform.openai.com/docs/api-reference/responses/create).
