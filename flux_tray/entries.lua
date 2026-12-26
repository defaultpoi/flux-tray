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
    for name, value in pairs(data.options or {}) do
        mp.set_property_native('file-local-options/' .. name, value)
    end
    if data.url then
        mp.set_property('stream-open-filename', data.url)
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
        held.watch:kill()
        held.hook:cont()
    end
end

mp.add_hook('on_load', 50, function(hook)
    local address = mp.get_property('path') or ''
    mp.osd_message('', 0)
    if known[address] then return apply(known[address]) end  -- (a saved file too: it is told its title)
    if address:sub(1, 7) ~= 'flux://' then return end
    hook:defer()
    waiting = {address = address, hook = hook, timer = mp.add_timeout(90, function()
        apply({why = 'No answer from the site: try this episode again from the app'})
        release()
    end), watch = mp.add_periodic_timer(0.2, function()
        -- next, previous or another file meanwhile: let go of this one. (Looked at again and again: a change told once
        -- by observe_property did not always arrive while mpv 0.42 waited on the hook.)
        local at = mp.get_property_number('playlist-pos', -1)
        if waiting and mp.get_property('playlist/' .. at .. '/filename') ~= waiting.address then
            mp.osd_message('', 0)
            release()
        end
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
