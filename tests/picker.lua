local plugin = dofile(assert(arg[1]) .. "/init.lua")
local action, settings_action, binding, state
local ctx = { session_id = "s", block_id = "b", client_id = "c" }
local function reset()
  state = { query = "show listening ports", pick = "1", rev = 1,
    block = "b", sessions = {"s"}, token = "1.2", calls = {}, prompts = {} }
  binding = nil
end
rex = {
  json = { encode = function(x) return x end, decode = function(x) return x end },
  session = { view = function() return {revision = state.rev, active_window_id = "w",
    windows = {{window_id = "w", focused_block_id = state.block}}} end },
  client = { inspect = function() return {client = {session_ids = state.sessions}, actions = {}} end },
  action = function(a) if a.name == "ai_command_settings" then settings_action = a else action = a end end,
  bind = function(k, a) binding = { k, a } end,
  bindings = function() return state.bindings or {} end,
  exec = function(argv, options)
    local op = argv[3]
    state.calls[#state.calls+1] = op
    local data = {}
    if op == "probe" then data.token = state.token
    elseif op == "search" then data.rows = {{command = "lsof -i :3000", summary = "List listeners", kind = state.kind or "Shell"}}
    elseif op == "stage" then
      assert(options.stdin.command == "lsof -i :3000" and options.stdin.block == "b")
      data.staged = not state.refuse
    else error(op) end
    return {ok = true, stdout = data}
  end,
  ui = {input = function() return state.query, "cancelled" end, pick = function(p)
    table.insert(state.prompts, p)
    if #state.prompts == 2 then return "close" end
    if state.switch then state.block = "other" end
    if state.change then state.rev = state.rev + 1 end
    return state.pick, "cancelled"
  end}
}
local function run(calls, count)
  action.run(ctx)
  assert(table.concat(state.calls, ",") == calls, table.concat(state.calls, ","))
  assert(#state.prompts == count)
end
reset(); plugin.setup()
assert(binding[1] == "shift+cmd+j" and binding[2] == action.name)
run("probe,search,stage", 1)
assert(state.prompts[1].items[1].title == "lsof -i :3000" and state.prompts[1].items[1].detail == "Shell")
reset(); state.pick = nil; run("probe,search", 1)
reset(); state.query = nil; run("probe", 0)
reset(); state.query = "  "; run("probe", 0)
reset(); state.switch = true; run("probe,search", 2)
assert(state.prompts[2].title:find("source pane is not focused"))
reset(); state.change = true; run("probe,search", 2)
assert(state.prompts[2].title:find("session changed"))
reset(); state.sessions = {"s", "other"}; run("search", 2)
assert(state.prompts[2].title:find("single attached session"))
reset(); state.refuse = true; run("probe,search,stage", 2)
reset(); state.token = nil; run("probe,search", 2)
reset(); state.bindings = {"existing"}; plugin.setup(); assert(not binding)
reset(); plugin.setup{key = false}; assert(not binding)
reset(); plugin.setup{key = "ctrl+space"}; assert(binding[1] == "ctrl+space")
print("Picker: both cancellations, stage, preview, target changes and shortcut options passed")

ctx.server = "remote"
rex.call = function(method, target)
  assert(target.session_id == "s" and target.block_id == "b")
  if method == "com.superlogical.terminal.modes" then return {screen = state.screen or "primary"} end
  if method == "com.superlogical.terminal.process" then return {foreground = {name = state.program or "bash"}} end
  assert(method == "block.event" and target.event.type == "paste" and target.event.payload.text == "lsof -i :3000")
  state.pastes = (state.pastes or 0) + 1
  return {}
end
reset(); run("search", 1); assert(state.pastes == 1 and state.prompts[1].title:find("no Return"))
reset(); state.pick = nil; run("search", 1); assert(not state.pastes)
reset(); state.switch = true; run("search", 2); assert(not state.pastes)
reset(); state.program = "cat"; run("search", 2); assert(not state.pastes)
reset(); state.kind = "Rex"; run("search", 2); assert(not state.pastes)
reset(); state.screen = "alternate"; run("search", 2); assert(not state.pastes)
ctx.server = nil

local launched, calls, selections = nil, {}, {}
rex.exec = setmetatable({start = function(argv, opts)
    assert(opts.detach and opts.stdout == false and opts.stderr == false)
    launched = argv[3]; return {}
end}, {__call = function(_, argv, opts)
    table.insert(calls, argv[3])
    return {ok=true, stdout={source="legacy Keychain", managed=true, model="gpt-4.1-mini"}}
end})
rex.ui.pick = function() return table.remove(selections, 1), "cancelled" end
rex.ui.input = function() return "gpt-4.1" end
for _, mode in ipairs({"key", "remove", "import-legacy", "model", "test", "cancel"}) do
  calls, selections, launched = {}, {mode ~= "cancel" and mode or nil, "Close"}, nil
  settings_action.run(ctx)
  if mode == "model" then assert(table.concat(calls, ",") == "settings,set-model")
  elseif mode == "test" then assert(table.concat(calls, ",") == "settings,test-key")
  elseif mode == "cancel" then assert(table.concat(calls, ",") == "settings")
  else assert(table.concat(calls, ",") == "settings,check-desktop" and launched == (mode == "key" and "set" or mode)) end
end
print("Settings: add, migrate, remove, model, test and cancel all routed correctly")
