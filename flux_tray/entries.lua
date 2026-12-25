-- Loaded into the shared mpv by flux-tray. A playlist entry `flux://...` is an episode by name; what it plays is said
-- later, by `script-message flux-entry <address> <json>`: {"url": ..., "options": {option: value}}, or {"why": ...}
-- when it cannot be had. mpv waits on the entry until then.
local utils = require 'mp.utils'
local known, waiting = {}, nil
mp.set_property_native('user-data/flux', true)  -- says to the app that this script is here
local BLANK = 'av://lavfi:color=black:size=1280x720:rate=1'

local function apply(data)
    -- the address comes from the app, not from the list: it is to be opened as one given to loadfile is
    mp.set_property_native('file-local-options/load-unsafe-playlists', true)
    if data.url then
        mp.set_property('stream-open-filename', data.url)
        for name, value in pairs(data.options or {}) do
            mp.set_property_native('file-local-options/' .. name, value)
        end
    else  -- a still, paused screen: an entry that failed would send mpv on to the next one, and that one to the next
        mp.set_property('stream-open-filename', BLANK)
        mp.set_property_native('file-local-options/pause', true)
        mp.osd_message(data.why or 'This episode cannot be played here', 600)
    end
end

local function release()
    local held = waiting
    waiting = nil
    if held then
        held.timer:kill()
        held.hook:cont()
    end
end

mp.add_hook('on_load', 50, function(hook)
    local address = mp.get_property('path') or ''
    if address:sub(1, 7) ~= 'flux://' then return end
    mp.osd_message('', 0)
    if known[address] then return apply(known[address]) end
    hook:defer()
    waiting = {address = address, hook = hook, timer = mp.add_timeout(90, function()
        apply({why = 'No answer from the site: try this episode again from the app'})
        release()
    end)}
    mp.osd_message('Looking up this episode...', 90)
end)

mp.register_script_message('flux-entry', function(address, text)
    local data = utils.parse_json(text)
    if not data then return end
    known[address] = data
    if waiting and waiting.address == address then
        mp.osd_message('', 0)
        apply(data)
        release()
    end
end)

-- next, previous or another file while an entry is waited for: let go of it
mp.observe_property('playlist-pos', 'number', function(_, at)
    if waiting and at and mp.get_property('playlist/' .. at .. '/filename') ~= waiting.address then
        mp.osd_message('', 0)
        release()
    end
end)
