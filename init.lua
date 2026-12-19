local M = {}

local function pane_revision(ctx)
  if not ctx.session_id or not ctx.block_id then return nil, "Rex did not identify the source pane" end
  local view = rex.session.view{ session_id = ctx.session_id }
  if not view then return nil, "could not inspect the source session" end
  for _, window in ipairs(view.windows or {}) do
    if window.window_id == view.active_window_id then
      if window.focused_block_id == ctx.block_id then return view.revision end
    end
  end
  return nil, "the source pane is not focused"
end

local function focused(ctx)
  if not ctx.client_id then return nil, "Rex did not identify the source client" end
  local info = rex.client.inspect{ client_id = ctx.client_id }
  local sessions = info and info.client and info.client.session_ids
  if not sessions or #sessions ~= 1 or sessions[1] ~= ctx.session_id then return nil, "could not verify a single attached session" end
  return pane_revision(ctx)
end

local shells = {sh=true, bash=true, dash=true, ash=true, zsh=true, fish=true, ksh=true,
  tcsh=true, csh=true, pwsh=true, powershell=true, cmd=true, nu=true}

local function remote_paste(ctx, revision, command)
  if type(command) ~= "string" or command == "" or command:find("[%c]") then
    return false, "only single-line commands can be pasted"
  end
  local target = {session_id = ctx.session_id, block_id = ctx.block_id, args = {}}
  local modes = rex.call("com.superlogical.terminal.modes", target)
  if not modes or modes.screen ~= "primary" then return false, "not a primary terminal screen" end
  local proc = rex.call("com.superlogical.terminal.process", target)
  local fg = proc and proc.foreground
  if not fg or not shells[(fg.name or ""):lower():gsub("%.exe$", "")] then
    return false, "the remote pane is not at a recognized foreground shell"
  end
  local now, why = pane_revision(ctx)
  if now ~= revision then return false, why or "the remote session changed during search" end
  local result, err = rex.call("block.event", {session_id = ctx.session_id, block_id = ctx.block_id,
    event = {type = "paste", payload = {text = command}}})
  if not result then error(err or "Remote paste was not confirmed. Check the pane before retrying.", 0) end
  return true
end

local function answer(value, reason, detail)
  if not value and reason ~= "cancelled" then
    error(detail or ("Rex palette: " .. tostring(reason)), 0)
  end
  return value
end

function M.setup(opts)
  opts = opts or {}
  local windows = package.config:sub(1, 1) == "\\" or os.getenv("OS") == "Windows_NT"
  local config = windows and os.getenv("APPDATA") or os.getenv("XDG_CONFIG_HOME") or (os.getenv("HOME") .. "/.config")
  local dir = opts.dir or (config .. "/rex/plugins/rex-ai-commands")
  local python = opts.python or (windows and "python" or "python3")
  local function helper(mode, payload)
    local result = rex.exec({ python, dir .. "/helper.py", mode }, {
      stdin = rex.json.encode(payload), timeout = (mode == "search" or mode == "test-key") and 27 or 3,
    })
    if not result then error("Cannot start the helper. Check the plugin directory and Python path.", 0) end
    if result.timed_out then error("Command search timed out. Try again.", 0) end
    if not result.ok then error("Cannot run the command helper. Check the installation.", 0) end
    local out = rex.json.decode(result.stdout)
    if out.error then error(out.error, 0) end
    return out
  end

  local function settings()
    local data = helper("settings", { model = opts.model, keychain = opts.keychain })
    local items = {
      {id = "key", title = "Add or replace managed key…", subtitle = data.source == "environment" and
        "OPENAI_API_KEY takes precedence while set" or "Private desktop dialog; never paste a key into this palette"},
      {id = "model", title = "Change model…", subtitle = data.model},
      {id = "test", title = "Test current credential", subtitle = "Read-only OpenAI authentication check"},
    }
    if data.source == "legacy Keychain" then
      table.insert(items, 1, {id = "import-legacy", title = "Use existing Mac Keychain key…", subtitle = "No need to paste it again"})
    end
    if data.managed then table.insert(items, {id = "remove", title = "Remove managed key…"}) end
    local pick = answer(rex.ui.pick{ title = "AI Command Search Settings · " .. data.source, items = items })
    if not pick then return end
    if pick == "key" or pick == "import-legacy" or pick == "remove" then
      helper("check-desktop", {})
      local h, err = rex.exec.start({ python, dir .. "/private_entry.py", pick == "key" and "set" or pick },
        { detach = true, stdout = false, stderr = false })
      if not h then error(err or "Cannot open local credential dialog.", 0) end
      return
    elseif pick == "model" then
      local model = answer(rex.ui.input{title = "OpenAI model ID (not an API key)", value = data.model})
      if not model then return end
      helper("set-model", {model = model})
    elseif pick == "test" then
      helper("test-key", {keychain = opts.keychain})
    end
    answer(rex.ui.pick{title = pick == "test" and "OpenAI accepted the credential" or "Settings updated", items = {"Close"}})
  end

  rex.action{ name = "ai_command_settings", title = "AI Command Search: Settings…",
    category = "Terminal", run = settings }

  local function run(ctx)
    local token
    local remote = ctx.server and ctx.server ~= ""
    local revision, reason
    if remote then revision, reason = pane_revision(ctx) else revision, reason = focused(ctx) end
    if revision and not remote then
      local probe = helper("probe", { block = ctx.block_id, explain = true })
      token, reason = probe.token, probe.reason
    end
    local query = answer(rex.ui.input{
      title = "AI Command Search", placeholder = "What do you want to do?",
      confirm = "Search with OpenAI",
    })
    if not query or not query:match("%S") then return end
    local client = ctx.client_id and rex.client.inspect{ client_id = ctx.client_id }
    local result = helper("search", {
      query = query, model = opts.model, keychain = opts.keychain, client = ctx.client_id, remote = not not remote,
      actions = client and client.actions or {}, rex_path = opts.rex_path,
    })
    local items = {}
    for i, row in ipairs(result.rows or {}) do
      local label = remote and row.kind == "Rex" and "Rex · local preview" or row.kind
      items[i] = { id = tostring(i), title = row.command, subtitle = row.summary, detail = label }
    end
    if #items == 0 then error("No matching command. Try a more specific question.", 0) end
    local title = remote and revision and "Paste into remote pane (no Return)" or "Review a command"
    local id = answer(rex.ui.pick{ title = title, items = items })
    if not id then return end
    local row = result.rows[tonumber(id)]
    if remote and row.kind == "Rex" then
      reason = "this Rex action targets the local client"
    elseif remote and revision then
      local pasted
      pasted, reason = remote_paste(ctx, revision, row.command)
      if pasted then return end
    elseif token then
      local now, focus_reason = focused(ctx)
      if now == revision then
        local out = helper("stage", { block = ctx.block_id, token = token, command = row.command })
        if out.staged then return end
        reason = "the original zsh prompt is no longer ready"
      else
        reason = focus_reason or "the Rex session changed during search"
      end
    end
    answer(rex.ui.pick{ title = "Preview only: " .. (reason or "could not verify the prompt"),
      items = {{ id = "close", title = row.command, subtitle = row.summary, detail = "Close" }} })
  end

  rex.action{ name = "ai_command_search", title = "AI Command Search…",
    category = "Terminal", description = "Find a shell command or Rex action without running it.", run = run }
  local key = opts.key
  if key == nil then key = windows and "ctrl+shift+j" or "shift+cmd+j" end
  if key and #rex.bindings{ key = key } == 0 then rex.bind(key, "ai_command_search") end
end

return M
