---
name: luau-roblox
description: Luau syntax, Roblox services, client/server boundaries and the mistakes that break scripts in Studio.
when_to_use: Writing or fixing any Roblox/Luau script, RemoteEvent, module or tool.
tags: [luau, roblox, scripting, game]
---

# Luau and Roblox

Luau is Lua 5.1 with types, `continue`, compound assignment, string
interpolation and generalized iteration. If you know Lua, the differences that
bite are below. If you do not, write small and test in Studio.

## Language differences that matter

```lua
-- types are optional, and they catch real bugs
local function score(hits: number, misses: number): number
    return hits / math.max(hits + misses, 1)
end

-- compound assignment exists
local n = 0
n += 1
n -= 1

-- string interpolation (backticks, not quotes)
print(`score is {n}`)

-- continue exists (Lua 5.1 has no continue)
for _, item in ipairs(items) do
    if item.skip then continue end
    handle(item)
end

-- generalized iteration: no pairs() needed
for key, value in table do
    print(key, value)
end
```

Still true from Lua: tables are the only container, `#t` is the array length,
arrays are 1-based, `nil` deletes a key, `and`/`or` short-circuit and
`x = a or b` is the default-value idiom.

## Where code goes

| Location | Runs | Use for |
| --- | --- | --- |
| `ServerScriptService` | server only | authority: damage, money, data, validation |
| `ServerStorage` | server only | server-side modules and assets |
| `ReplicatedStorage` | both | shared modules, RemoteEvents, config |
| `StarterPlayer/StarterPlayerScripts` | client only | input, camera, UI logic |
| `StarterGui` | client only | screens and HUD |
| `Workspace` scripts | server | map logic, but prefer ServerScriptService |

The client can see everything in `ReplicatedStorage` and `Workspace`. Never put
an admin key, a webhook URL or a secret there.

## Services you will actually use

```lua
local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local TweenService = game:GetService("TweenService")
local MarketplaceService = game:GetService("MarketplaceService")
local DataStoreService = game:GetService("DataStoreService")
local CollectionService = game:GetService("CollectionService")
```

`game:GetService("X")` is the only correct way to get a service. `game.X` works
until it does not.

## Client-server communication

```lua
-- ReplicatedStorage/Remotes/DealDamage (RemoteEvent)
local remote = game:GetService("ReplicatedStorage"):WaitForChild("Remotes"):WaitForChild("DealDamage")

-- server: listen, validate, then act
remote.OnServerEvent:Connect(function(player, targetName, amount)
    if typeof(targetName) ~= "string" or typeof(amount) ~= "number" then return end
    if amount <= 0 or amount > 100 then return end   -- never trust the client
    local target = Players:FindFirstChild(targetName)
    if not target or not target.Character then return end
    local humanoid = target.Character:FindFirstChildOfClass("Humanoid")
    if humanoid then humanoid:TakeDamage(amount) end
end)

-- client: fire, and never assume it worked
remote:FireServer(target.Name, 25)
```

Rules that prevent 90% of exploit reports:

- The server decides. The client asks.
- Validate every argument: type, range, ownership, rate.
- Rate-limit per player with a `os.clock()` timestamp table.
- `RemoteFunction` from client to server yields and can hang the client; prefer
  two RemoteEvents.
- Anything the client sends can be forged, including the player it claims to be.

## Timing

```lua
task.wait(0.5)      -- yields the thread, better than wait()
task.spawn(fn)      -- run now, do not wait
task.defer(fn)      -- run at the end of the current resumption cycle
task.delay(2, fn)   -- run later
RunService.Heartbeat:Connect(function(dt) ... end)  -- every frame, server + client
RunService.RenderStepped:Connect(function(dt) ... end) -- client only, per frame
```

`while true do ... end` without a `task.wait()` freezes the script and Studio
will warn "script exhausted execution time".

## Common runtime errors and what they mean

| Error | Cause | Fix |
| --- | --- | --- |
| `attempt to index nil with 'X'` | the object is not there yet | `:WaitForChild("X")` or check first |
| `Infinite yield possible on ...:WaitForChild` | the name is wrong or it never replicates | check the path and spelling |
| `attempt to call a nil value` | function name wrong, or module returned nothing | check the module's `return` |
| `Unable to cast value to Object` | passed a string where an Instance is needed | `Players:FindFirstChild(name)` |
| `Script timeout` | a loop without yield | add `task.wait()` |

## Structure that scales

```lua
-- ReplicatedStorage/Modules/Config.lua
local Config = {
    MaxHealth = 100,
    RoundSeconds = 180,
}
return Config
```

```lua
-- ServerScriptService/RoundService.server.lua
local Config = require(game:GetService("ReplicatedStorage").Modules.Config)
local state = { running = false, timeLeft = 0 }

local function startRound()
    if state.running then return end
    state.running = true
    state.timeLeft = Config.RoundSeconds
    while state.timeLeft > 0 do
        task.wait(1)
        state.timeLeft -= 1
    end
    state.running = false
end
```

One module, one job, and a `require` at the top. Modules return a table; a
module that returns nothing gives you `attempt to call a nil value` later.

## Checklist before you call a Luau script done

- [ ] Every `WaitForChild` name matches the real object name.
- [ ] Server code validates every client argument.
- [ ] No secrets in `ReplicatedStorage`, `Workspace` or a LocalScript.
- [ ] Loops that can run long have a `task.wait()`.
- [ ] `--!strict` at the top if types are used, and the script has no red
      squiggles in Studio.
