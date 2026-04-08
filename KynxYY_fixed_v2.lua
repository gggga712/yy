local KYNXYY_VERSION = "11.12.0"
local WHITELIST_ENABLED = true

-- ============================================================
-- SAFE LOGGING  (defined first — used everywhere)
-- ============================================================
local LOG_DEPTH = 0
local MAX_LOG_DEPTH = 5

local function safeLog(message, level)
	LOG_DEPTH = LOG_DEPTH + 1
	if LOG_DEPTH > MAX_LOG_DEPTH then
		warn("[LOG] Max recursion depth exceeded")
		LOG_DEPTH = 0
		return
	end
	level = level or "INFO"
	local ok, _ = pcall(function()
		local msg = string.format("[%s][%s] %s", os.date("%X"), level, tostring(message))
		if level == "WARN" or level == "ERROR" then warn(msg) else print(msg) end
	end)
	LOG_DEPTH = LOG_DEPTH - 1
	if not ok and LOG_DEPTH == 0 then
		warn("[LOG] " .. tostring(message))
	end
end

safeLog("[KynxYY] v" .. KYNXYY_VERSION .. " starting", "INFO")

-- ============================================================
-- TABLE UTILITIES
-- ============================================================
local tbl = {}

function tbl.contains(t, v)
	for i = 1, #t do if t[i] == v then return true end end
	return false
end

function tbl.find(t, fn)
	for i = 1, #t do if fn(t[i], i) then return t[i], i end end
	return nil
end

function tbl.filter(t, fn)
	local out = {}
	for i = 1, #t do if fn(t[i], i) then out[#out + 1] = t[i] end end
	return out
end

function tbl.map(t, fn)
	local out = {}
	for i = 1, #t do out[i] = fn(t[i], i) end
	return out
end

function tbl.indexOf(t, v)
	for i = 1, #t do if t[i] == v then return i end end
	return nil
end

function tbl.removeValue(t, v)
	local i = tbl.indexOf(t, v)
	if i then table.remove(t, i); return true end
	return false
end

function tbl.each(t, fn)
	for i = 1, #t do fn(t[i], i) end
end

function tbl.count(d)
	local n = 0
	for _ in next, d do n = n + 1 end
	return n
end

function tbl.keys(d, sort)
	local out = {}
	for k in next, d do out[#out + 1] = k end
	if sort then table.sort(out) end
	return out
end

function tbl.values(d)
	local out = {}
	for _, v in next, d do out[#out + 1] = v end
	return out
end

function tbl.eachDict(d, fn)
	for k, v in next, d do fn(v, k) end
end

-- ============================================================
-- SERVICES
-- ============================================================
local HttpService        = game:GetService("HttpService")
local Players            = game:GetService("Players")
local ReplicatedStorage  = game:GetService("ReplicatedStorage")
local DataStoreService   = game:GetService("DataStoreService")
local MessagingService   = game:GetService("MessagingService")
local MarketplaceService = game:GetService("MarketplaceService")
local RunService         = game:GetService("RunService")

local API_URL = "https://02bab1f2-9ec5-4748-8513-c41b0a3759d4-00-3lv2ler3wjcfr.sisko.replit.dev/"

-- ============================================================
-- FORWARD DECLARATIONS  (locals declared before use)
-- ============================================================
local BanAsync
local BanAsyncAll
local NormalBanAsync
local TempBanAsync
local checkTempBan
local NormalUnbanAsync
local UnbanAsync
local unBanAsync
local UnbanAsyncList
local cleanupFalsePositiveBans
local checkPCBan
local banAllLinkedAccounts
local saveToAllBansList
local removeFromAllBansList
local logUserAction
local isOfficialBanAPIAvailable
local OfficialBanAsync
local getPlayerNotes
local getAllBans
local getLinkedAccounts
local saveToBanHistory
local isAssetBlacklisted
local extractPossibleAssetIds
local normalizeAssetId
local crossServerKick
local alertBanExecuted
local broadcastBanToServers
local broadcastUnbanToServers
local broadcastKickToServers

-- FIX: PersonalMessageEvent declared here so sendAlert can use it safely
local PersonalMessageEvent

-- ============================================================
-- FALSE-POSITIVE BAN GUARD
-- ============================================================
local FALSE_POSITIVE_MARKERS = {
	"kynyyabuseheartbeat",
	"kynyyabuse",
	"kynyykynyycheat",
	"kynyycheatheartbeat",
}

local function isFalsePositiveBan(reason)
	if not reason then return false end
	local lower = string.lower(tostring(reason))
	return tbl.find(FALSE_POSITIVE_MARKERS, function(m)
		return string.find(lower, m, 1, true)
	end) ~= nil
end

-- ============================================================
-- REASON SANITIZER
-- ============================================================
local function stripBanPrefixes(reason)
	if not reason then return "KynxYY" end
	reason = tostring(reason)
	local prev
	repeat
		prev   = reason
		reason = reason:gsub("^Device ban: ", "")
		reason = reason:gsub("^PC Ban | Reason: ", "")
		reason = reason:gsub("^Reason: ", "")
		reason = reason:gsub("^Alt account of banned user %(Main ID: %d+%) | ", "")
		reason = reason:gsub("^Linked to banned account %(ID: %d+%) | ", "")
		reason = reason:gsub("^Same device as banned user %(ID: %d+%) | ", "")
	until reason == prev
	return reason ~= "" and reason or "KynxYY"
end

-- ============================================================
-- BAN WHITELIST CACHE
-- ============================================================
local BanWhitelistCache = {}

local function isWhitelisted(userId)
	if not WHITELIST_ENABLED then return false end
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	return BanWhitelistCache[userId] ~= nil
end

-- ============================================================
-- SAFE KICK
-- ============================================================
local function safeKickPlayer(player, message)
	if not player or not player:IsA("Player") or player.Parent == nil then return false end
	if isWhitelisted(player.UserId) then
		safeLog("[Whitelist] Kick BLOCKED for " .. player.UserId, "WARN")
		return false
	end
	local ok, err = pcall(function() player:Kick(tostring(message)) end)
	if not ok then safeLog("Kick failed: " .. tostring(err), "WARN"); return false end
	safeLog("Kicked: " .. player.Name)
	return true
end

-- ============================================================
-- HTTP HELPERS
-- ============================================================
local HTTP_DISABLED = "HTTP_DISABLED"
local _httpEnabled  = nil

local function _isHttpDisabledError(msg)
	if not msg then return false end
	local lower = string.lower(tostring(msg))
	for _, pat in ipairs({ "not enabled", "http requests are not enabled", "httpenabled" }) do
		if string.find(lower, pat, 1, true) then return true end
	end
	return false
end

local function safeHttpRequest(url, method, data)
	if _httpEnabled == false then return nil, HTTP_DISABLED end
	local ok, result = pcall(function()
		if method == "GET" then
			return HttpService:GetAsync(url, true)
		elseif method == "POST" then
			local body = data and HttpService:JSONEncode(data) or ""
			return HttpService:PostAsync(url, body, Enum.HttpContentType.ApplicationJson, true)
		end
	end)
	if ok then
		_httpEnabled = true
		return result, nil
	end
	if _isHttpDisabledError(result) then
		if _httpEnabled ~= false then
			_httpEnabled = false
			safeLog("[HTTP] HTTP disabled. Enable via Creator Dashboard → Security → Allow HTTP Requests.", "WARN")
		end
		return nil, HTTP_DISABLED
	end
	return nil, result
end

-- ============================================================
-- DATASTORE OPERATION
-- ============================================================
local function safeDataStoreOperation(store, operation, ...)
	if not store then return nil, "DataStore not initialized" end
	local args = { ... }
	if #args == 0 then return nil, "No arguments" end
	local ok, result = pcall(function()
		if operation == "get" then
			return store:GetAsync(args[1])
		elseif operation == "set" then
			return store:SetAsync(args[1], args[2])
		elseif operation == "remove" then
			return store:RemoveAsync(args[1])
		elseif operation == "update" then
			local cb = args[2]
			return store:UpdateAsync(args[1], function(cur)
				local cbOk, cbRes = pcall(cb, cur)
				if not cbOk then error("Callback error: " .. tostring(cbRes), 2) end
				return cbRes
			end)
		else
			error("Unknown op: " .. tostring(operation))
		end
	end)
	if not ok then
		safeLog("DataStore (" .. operation .. ") error: " .. tostring(result), "WARN")
		return nil, result
	end
	return result, nil
end

-- ============================================================
-- DATASTORE INIT
-- ============================================================
local BanStore, AllBansStore, PCBanStore, AssetBlacklistStore
local PlayerNotesStore, UserLogsStore, AccountLinksStore
local TempBanStore, BanHistoryStore, BanWhitelistStore, CommandQueueStore

local function initializeDataStores()
	local ok, err = pcall(function()
		BanStore            = DataStoreService:GetDataStore("PlayerBans")
		AllBansStore        = DataStoreService:GetDataStore("AllBansList")
		PCBanStore          = DataStoreService:GetDataStore("PCPlayerBans")
		AssetBlacklistStore = DataStoreService:GetDataStore("AssetBlacklist")
		PlayerNotesStore    = DataStoreService:GetDataStore("PlayerNotes")
		UserLogsStore       = DataStoreService:GetDataStore("UserLogs")
		AccountLinksStore   = DataStoreService:GetDataStore("AccountLinks")
		TempBanStore        = DataStoreService:GetDataStore("TempBans")
		BanHistoryStore     = DataStoreService:GetDataStore("BanHistory")
		BanWhitelistStore   = DataStoreService:GetDataStore("BanWhitelist_v2")
		CommandQueueStore   = DataStoreService:GetDataStore("KynxYY_CommandQueue")
		safeLog("DataStores initialized", "INFO")
	end)
	if not ok then
		safeLog("DataStore init failed: " .. tostring(err), "ERROR")
		local function mock()
			return {
				GetAsync    = function() return nil end,
				SetAsync    = function() end,
				RemoveAsync = function() end,
				UpdateAsync = function(_, _, cb) pcall(cb, nil) end,
			}
		end
		BanStore            = mock(); AllBansStore    = mock(); PCBanStore          = mock()
		AssetBlacklistStore = mock(); PlayerNotesStore = mock(); UserLogsStore      = mock()
		AccountLinksStore   = mock(); TempBanStore    = mock(); BanHistoryStore     = mock()
		BanWhitelistStore   = mock(); CommandQueueStore = mock()
		return false
	end
	return true
end

-- ============================================================
-- REMOTE EVENTS
-- ============================================================
local AnnouncementEvent, BroadcastEvent, ShutdownEvent

local function initializeEvents()
	local ok, err = pcall(function()
		local function getOrCreate(name)
			local ev = ReplicatedStorage:FindFirstChild(name)
			if not ev then
				ev = Instance.new("RemoteEvent", ReplicatedStorage)
				ev.Name = name
			end
			return ev
		end
		AnnouncementEvent    = getOrCreate("AnnouncementEvent")
		BroadcastEvent       = getOrCreate("BroadcastEvent")
		ShutdownEvent        = getOrCreate("ShutdownEvent")
		PersonalMessageEvent = getOrCreate("PersonalMessageEvent")
		safeLog("RemoteEvents initialized", "INFO")
	end)
	if not ok then
		safeLog("RemoteEvents failed: " .. tostring(err), "ERROR")
		local function fake(label)
			return {
				FireAllClients = function(_, m) safeLog(label .. "(all): " .. tostring(m), "WARN") end,
				FireClient     = function(_, _, m) safeLog(label .. "(1): " .. tostring(m), "WARN") end,
			}
		end
		AnnouncementEvent    = fake("Announce")
		BroadcastEvent       = fake("Broadcast")
		ShutdownEvent        = fake("Shutdown")
		PersonalMessageEvent = fake("PersonalMsg")
		return false
	end
	return true
end

-- ============================================================
-- ASSET ID NORMALIZATION  (defined before any caller)
-- ============================================================
normalizeAssetId = function(raw)
	if not raw then return nil end
	raw = tostring(raw):gsub("%s+", ""):lower()
	local num = nil
	local hex = raw:match("^0x([0-9a-f]+)$")
	if hex then num = tonumber(hex, 16) end
	if not num then
		local bin = raw:match("^0b([01]+)$")
		if bin then
			local n = 0
			for i = 1, #bin do n = n * 2 + (bin:sub(i,i) == "1" and 1 or 0) end
			num = n
		end
	end
	if not num then
		local oct = raw:match("^0o([0-7]+)$") or raw:match("^0([0-7]+)$")
		if oct then num = tonumber(oct, 8) end
	end
	if not num then num = tonumber(raw) end
	if not num then num = tonumber(raw:gsub("[_,]", "")) end
	if num and num > 0 then return tostring(math.floor(num)) end
	return nil
end

extractPossibleAssetIds = function(src)
	if not src or src == "" then return {} end
	local candidates, seen = {}, {}
	local function add(raw)
		local norm = normalizeAssetId(raw)
		if norm and not seen[norm] then seen[norm] = true; candidates[#candidates + 1] = norm end
	end
	for n in src:gmatch("%d[%d_,]+%d") do add(n) end
	for n in src:gmatch("%d%d%d%d%d+") do add(n) end
	for h in src:gmatch("0[xX][0-9a-fA-F]+") do add(h) end
	for b in src:gmatch("0[bB][01]+") do add(b) end
	for s in src:gmatch("[0-9]+%.?[0-9]*[eE][%+%-]?[0-9]+") do add(s) end
	for args in src:gmatch("string%.char%(([^)]+)%)") do
		local dec = ""
		for ns in args:gmatch("%d+") do
			local n = tonumber(ns)
			if n then dec = dec .. string.char(math.min(n, 127)) end
		end
		for n in dec:gmatch("%d%d%d%d%d+") do add(n) end
	end
	for rev in src:gmatch('string%.reverse%("([^"]+)"%)') do add(rev:reverse()) end
	return candidates
end

local function validateAssetId(assetId)
	local num = tonumber(tostring(assetId))
	if not num or num <= 0 then return false, "Invalid ID" end
	local ok, info = pcall(function() return MarketplaceService:GetProductInfo(num) end)
	if not ok or not info then return false, "Asset not found" end
	if info.AssetTypeId == 0 then return false, "Asset moderated" end
	return true, info
end

-- ============================================================
-- INTERNAL UNBAN HELPER  (used in addToWhitelist)
-- FIX: uses forward-declared locals safely via pcall guards
-- ============================================================
local function _removeAllBansForUser(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	-- isOfficialBanAPIAvailable is defined later; guard with pcall
	pcall(function()
		if isOfficialBanAPIAvailable and isOfficialBanAPIAvailable() then
			Players:UnbanAsync({ UserIds = { userId }, ApplyToUniverse = true })
		end
	end)
	pcall(function() safeDataStoreOperation(PCBanStore,   "remove", tostring(userId)) end)
	pcall(function() safeDataStoreOperation(BanStore,     "remove", tostring(userId)) end)
	pcall(function() safeDataStoreOperation(TempBanStore, "remove", tostring(userId)) end)
	-- removeFromAllBansList is defined later; guard with pcall
	pcall(function()
		if removeFromAllBansList then removeFromAllBansList(userId) end
	end)
end

-- ============================================================
-- BAN WHITELIST SYSTEM
-- ============================================================
local function loadBanWhitelist()
	local ok, err = pcall(function()
		local list = safeDataStoreOperation(BanWhitelistStore, "get", "whitelist_ids") or {}
		if type(list) ~= "table" then list = {} end
		local loaded, invalid = 0, 0
		local validList = {}
		tbl.each(list, function(entry)
			if type(entry) == "table" and entry.userId then
				local uid = tonumber(entry.userId)
				if uid and uid > 0 then
					BanWhitelistCache[uid] = {
						addedBy   = tostring(entry.addedBy or "System"),
						timestamp = tonumber(entry.timestamp) or os.time(),
						date      = entry.date or os.date("%Y-%m-%d %H:%M:%S"),
					}
					validList[#validList + 1] = entry
					loaded = loaded + 1
				else
					invalid = invalid + 1
				end
			else
				invalid = invalid + 1
			end
		end)
		if invalid > 0 then
			safeDataStoreOperation(BanWhitelistStore, "set", "whitelist_ids", validList)
			safeLog("[Whitelist] Pruned " .. invalid .. " invalid entries", "WARN")
		end
		safeLog("[Whitelist] Loaded " .. loaded .. " valid user(s)", "INFO")
	end)
	if not ok then safeLog("[Whitelist] Load failed: " .. tostring(err), "ERROR") end
end

local function saveWhitelistToStore()
	local list = {}
	tbl.eachDict(BanWhitelistCache, function(data, userId)
		list[#list + 1] = {
			userId    = userId,
			addedBy   = data.addedBy,
			timestamp = data.timestamp,
			date      = data.date,
		}
	end)
	pcall(function() safeDataStoreOperation(BanWhitelistStore, "set", "whitelist_ids", list) end)
end

local function addToWhitelist(userId, addedBy)
	userId  = tonumber(userId)  or 0
	addedBy = tostring(addedBy or "System")
	if userId == 0 or userId < 0 then return false, "Invalid UserId" end
	if BanWhitelistCache[userId] then return false, "UserId " .. userId .. " already whitelisted" end
	BanWhitelistCache[userId] = {
		addedBy   = addedBy,
		timestamp = os.time(),
		date      = os.date("%Y-%m-%d %H:%M:%S"),
	}
	saveWhitelistToStore()
	_removeAllBansForUser(userId)
	safeLog("[Whitelist] Added UserId " .. userId .. " by " .. addedBy, "INFO")
	return true, "UserId " .. userId .. " added to whitelist"
end

local function removeFromWhitelist(userId, removedBy)
	userId    = tonumber(userId)    or 0
	removedBy = tostring(removedBy or "System")
	if userId == 0 then return false, "Invalid UserId" end
	if not BanWhitelistCache[userId] then return false, "UserId " .. userId .. " not whitelisted" end
	BanWhitelistCache[userId] = nil
	saveWhitelistToStore()
	safeLog("[Whitelist] Removed UserId " .. userId .. " by " .. removedBy, "INFO")
	return true, "UserId " .. userId .. " removed from whitelist"
end

local function getWhitelistAll()
	local list = {}
	tbl.eachDict(BanWhitelistCache, function(data, userId)
		list[#list + 1] = {
			userId    = userId,
			addedBy   = data.addedBy,
			timestamp = data.timestamp,
			date      = data.date,
		}
	end)
	table.sort(list, function(a, b) return (a.timestamp or 0) < (b.timestamp or 0) end)
	return list
end

-- ============================================================
-- ALERT SYSTEM
-- ============================================================
local ALERT_ADMIN_IDS = {
	1897513544, 2061851678, 3518888067,
	17000297, 90491699, 3673137505, 15106403,
}
local AlertCooldowns = {}
local ALERT_COOLDOWN = 60

local function isAlertOnCooldown(subject, alertType)
	local key  = tostring(subject) .. "_" .. tostring(alertType)
	local last = AlertCooldowns[key] or 0
	if tick() - last < ALERT_COOLDOWN then return true end
	AlertCooldowns[key] = tick()
	return false
end

local function sendAlert(level, title, details)
	level   = level   or "INFO"
	title   = tostring(title   or "Alert")
	details = tostring(details or "")
	local message = string.format("[ KynxYY | %s ]\n%s\n%s", level, title, details)
	safeLog(string.format("[Alert][%s] %s | %s", level, title, details),
		level == "CRITICAL" and "ERROR" or "WARN")
	-- FIX: PersonalMessageEvent may be nil if initializeEvents hasn't run yet
	if not PersonalMessageEvent then return end
	tbl.each(ALERT_ADMIN_IDS, function(adminId)
		local p = Players:GetPlayerByUserId(adminId)
		if p then pcall(function() PersonalMessageEvent:FireClient(p, message) end) end
	end)
	tbl.each(Players:GetPlayers(), function(p)
		local ok, isAdmin = pcall(function() return p:GetAttribute("KynxYY_Admin") == true end)
		if ok and isAdmin then pcall(function() PersonalMessageEvent:FireClient(p, message) end) end
	end)
end

-- FIX: alertBanExecuted assigned as a proper local function (was global-assigned later)
alertBanExecuted = function(userId, username, reason, banType, executor)
	if isAlertOnCooldown(userId, "ban") then return end
	sendAlert("WARN",
		string.format("%s: %s", tostring(banType or "Ban"), tostring(username)),
		string.format("UserId: %d | Reason: %s | By: %s",
			userId, tostring(reason), tostring(executor)))
end

local function alertCustom(level, title, details)
	sendAlert(level or "INFO", title or "Alert", details or "")
end

local function addAlertAdmin(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	if tbl.contains(ALERT_ADMIN_IDS, userId) then return false end
	ALERT_ADMIN_IDS[#ALERT_ADMIN_IDS + 1] = userId
	return true
end

local function removeAlertAdmin(userId)
	userId = tonumber(userId) or 0
	return tbl.removeValue(ALERT_ADMIN_IDS, userId)
end

local function getAlertAdmins() return ALERT_ADMIN_IDS end

local function setRuntimeAdmin(userId, value)
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	local p = Players:GetPlayerByUserId(userId)
	if not p then return false end
	pcall(function() p:SetAttribute("KynxYY_Admin", value == true) end)
	return true
end

local function setupAlertSystem()
	task.spawn(function()
		while true do
			task.wait(60)
			local now, expired = tick(), {}
			tbl.eachDict(AlertCooldowns, function(t, k)
				if now - t > ALERT_COOLDOWN * 2 then expired[#expired + 1] = k end
			end)
			tbl.each(expired, function(k) AlertCooldowns[k] = nil end)
		end
	end)
	safeLog("[Alert] System active (" .. #ALERT_ADMIN_IDS .. " admin(s))", "INFO")
end

-- ============================================================
-- AUTO-UNBAN  (uses removeFromAllBansList — forward declared)
-- ============================================================
local function runAutoUnban()
	task.spawn(function()
		while true do
			task.wait(5)
			pcall(function()
				local list = safeDataStoreOperation(AllBansStore, "get", "all_bans_list") or {}
				if type(list) ~= "table" then return end
				local now = os.time()
				tbl.each(list, function(userId)
					pcall(function()
						local banData = safeDataStoreOperation(BanStore, "get", tostring(userId))
						if banData then
							local dur  = banData.duration  or -1
							local time = banData.timestamp or 0
							if dur > 0 and now >= time + (dur * 86400) then
								safeDataStoreOperation(BanStore, "remove", tostring(userId))
								removeFromAllBansList(userId)
								if isOfficialBanAPIAvailable() then
									pcall(function()
										Players:UnbanAsync({ UserIds = { userId }, ApplyToUniverse = true })
									end)
								end
								safeLog("[AutoUnban] Timed ban expired: " .. userId, "INFO")
							end
						end
						local tempData = safeDataStoreOperation(TempBanStore, "get", tostring(userId))
						if tempData and type(tempData) == "table"
							and tempData.banType    == "temp"
							and tempData.firstKickTime == nil
							and now >= (tempData.expiresAt or 0)
						then
							safeDataStoreOperation(TempBanStore, "remove", tostring(userId))
							removeFromAllBansList(userId)
							safeLog("[AutoUnban] Temp ban expired: " .. userId, "INFO")
						end
					end)
				end)
			end)
		end
	end)
	safeLog("[AutoUnban] Active", "INFO")
end

-- ============================================================
-- COMMAND RATE LIMITING
-- ============================================================
local COMMAND_COOLDOWNS = {}

local function checkCommandCooldown(executor, command, secs)
	secs     = secs     or 10
	executor = tostring(executor or "unknown")
	command  = tostring(command  or "unknown")
	COMMAND_COOLDOWNS[executor] = COMMAND_COOLDOWNS[executor] or {}
	local last = COMMAND_COOLDOWNS[executor][command] or 0
	local now  = tick()
	if now - last < secs then return false, math.ceil(secs - (now - last)) end
	COMMAND_COOLDOWNS[executor][command] = now
	return true
end

-- ============================================================
-- ACCOUNT LINKING
-- ============================================================
local function linkAccounts(userId1, userId2, reason)
	if userId1 == userId2 then return end
	userId1 = tonumber(userId1) or 0
	userId2 = tonumber(userId2) or 0
	if userId1 == 0 or userId2 == 0 then return end
	pcall(function()
		local key1   = "linked_" .. tostring(userId1)
		local links1 = safeDataStoreOperation(AccountLinksStore, "get", key1) or {}
		if not tbl.find(links1, function(e) return e.userId == userId2 end) then
			links1[#links1 + 1] = { userId = userId2, timestamp = os.time(), reason = reason or "Manual" }
			safeDataStoreOperation(AccountLinksStore, "set", key1, links1)
		end
		local key2   = "linked_" .. tostring(userId2)
		local links2 = safeDataStoreOperation(AccountLinksStore, "get", key2) or {}
		if not tbl.find(links2, function(e) return e.userId == userId1 end) then
			links2[#links2 + 1] = { userId = userId1, timestamp = os.time(), reason = reason or "Manual" }
			safeDataStoreOperation(AccountLinksStore, "set", key2, links2)
		end
	end)
end

getLinkedAccounts = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return {} end
	local ok, result = pcall(function()
		return safeDataStoreOperation(AccountLinksStore, "get", "linked_" .. tostring(userId)) or {}
	end)
	return ok and result or {}
end

-- ============================================================
-- BAN HISTORY
-- ============================================================
saveToBanHistory = function(userId, entry)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	pcall(function()
		safeDataStoreOperation(BanHistoryStore, "update", "history_" .. tostring(userId), function(existing)
			if type(existing) ~= "table" then existing = {} end
			existing[#existing + 1] = {
				action    = entry.action    or "ban",
				reason    = entry.reason    or "KynxYY",
				executor  = entry.executor  or "System",
				username  = entry.username  or "Unknown",
				banType   = entry.banType   or "pc",
				duration  = entry.duration  or -1,
				timestamp = os.time(),
				date      = os.date("%Y-%m-%d %H:%M:%S"),
			}
			if #existing > 50 then table.remove(existing, 1) end
			return existing
		end)
	end)
end

local function getBanHistory(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return {} end
	local ok, result = pcall(function()
		local h = safeDataStoreOperation(BanHistoryStore, "get", "history_" .. tostring(userId)) or {}
		table.sort(h, function(a, b) return (a.timestamp or 0) > (b.timestamp or 0) end)
		return h
	end)
	return ok and result or {}
end

-- ============================================================
-- ALL BANS LIST
-- ============================================================
saveToAllBansList = function(userId, banData)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	pcall(function()
		safeDataStoreOperation(AllBansStore, "set", "ban_" .. tostring(userId), {
			userid    = userId,
			timestamp = banData.timestamp or os.time(),
			duration  = banData.duration  or -1,
			reason    = banData.reason    or "KynxYY",
			username  = banData.username  or "Unknown",
			executor  = banData.executor  or "System",
			banType   = banData.banType   or "normal",
		})
		safeDataStoreOperation(AllBansStore, "update", "all_bans_list", function(list)
			if type(list) ~= "table" then list = {} end
			if not tbl.contains(list, userId) then list[#list + 1] = userId end
			return list
		end)
	end)
end

removeFromAllBansList = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	pcall(function()
		safeDataStoreOperation(AllBansStore, "remove", "ban_" .. tostring(userId))
		safeDataStoreOperation(AllBansStore, "update", "all_bans_list", function(list)
			if type(list) ~= "table" then list = {} end
			return tbl.filter(list, function(id) return id ~= userId end)
		end)
	end)
end

getAllBans = function()
	local allBans = {}
	pcall(function()
		local list = safeDataStoreOperation(AllBansStore, "get", "all_bans_list") or {}
		if type(list) ~= "table" then return end
		tbl.each(list, function(userId)
			local d = safeDataStoreOperation(AllBansStore, "get", "ban_" .. tostring(userId))
			if d then
				allBans[#allBans + 1] = {
					userid    = d.userid    or userId,
					username  = d.username  or "Unknown",
					reason    = d.reason    or "KynxYY",
					timestamp = d.timestamp or 0,
					duration  = d.duration  or -1,
					executor  = d.executor  or "System",
					banType   = d.banType   or "normal",
				}
			end
		end)
	end)
	return allBans
end

-- FIX: checkPCBan defined here — before any caller
checkPCBan = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return false, nil end
	local data = safeDataStoreOperation(PCBanStore, "get", tostring(userId))
	return data ~= nil, data
end

-- ============================================================
-- OFFICIAL BAN API
-- ============================================================
isOfficialBanAPIAvailable = function()
	if RunService:IsStudio() then return false end
	local ok = pcall(function() return Players.BanAsync ~= nil end)
	return ok
end

OfficialBanAsync = function(userId, durationSeconds, displayReason, privateReason, excludeAlts)
	local ok, err = pcall(function()
		Players:BanAsync({
			UserIds            = { userId },
			ApplyToUniverse    = true,
			Duration           = durationSeconds,
			DisplayReason      = displayReason,
			PrivateReason      = privateReason,
			ExcludeAltAccounts = excludeAlts or false,
		})
	end)
	if ok then safeLog("Official BanAPI: banned " .. userId); return true end
	safeLog("Official BanAPI failed " .. userId .. ": " .. tostring(err), "ERROR")
	return false, err
end

local function OfficialUnbanAsync(userId)
	local ok, err = pcall(function()
		Players:UnbanAsync({ UserIds = { userId }, ApplyToUniverse = true })
	end)
	if ok then safeLog("Official UnbanAPI: unbanned " .. userId); return true end
	safeLog("Official UnbanAPI failed " .. userId .. ": " .. tostring(err), "ERROR")
	return false, err
end

-- ============================================================
-- CROSS-SERVER SYNC
-- ============================================================
local SYNC_TOPIC_BAN   = "KynxYY_BanSync"
local SYNC_TOPIC_UNBAN = "KynxYY_UnbanSync"
local SYNC_TOPIC_KICK  = "KynxYY_KickSync"
local SyncLastSent     = {}
local SYNC_COOLDOWN    = 2
local _msgAvailable    = nil

local function isMessagingAvailable()
	if _msgAvailable ~= nil then return _msgAvailable end
	local ok = pcall(function() return MessagingService ~= nil end)
	_msgAvailable = ok
	return ok
end

local function syncPublish(topic, payload)
	if not isMessagingAvailable() then return false end
	local ok, err = pcall(function()
		MessagingService:PublishAsync(topic, HttpService:JSONEncode(payload))
	end)
	if not ok then
		if string.find(tostring(err), "Studio", 1, true)
			or string.find(tostring(err), "not available", 1, true)
			or string.find(tostring(err), "throttle", 1, true)
		then
			_msgAvailable = false
		end
		safeLog("[CrossServer] Publish failed: " .. tostring(err), "WARN")
		return false
	end
	return true
end

broadcastBanToServers = function(userId, reason, banType)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	local now = tick()
	if SyncLastSent[userId] and (now - SyncLastSent[userId]) < SYNC_COOLDOWN then return end
	SyncLastSent[userId] = now
	syncPublish(SYNC_TOPIC_BAN, {
		userId  = userId,
		reason  = tostring(reason  or "KynxYY"),
		banType = tostring(banType or "pc"),
		sentAt  = os.time(),
	})
end

broadcastUnbanToServers = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	syncPublish(SYNC_TOPIC_UNBAN, { userId = userId, sentAt = os.time() })
end

broadcastKickToServers = function(userId, reason)
	userId = tonumber(userId) or 0
	if userId == 0 then return end
	syncPublish(SYNC_TOPIC_KICK, {
		userId = userId,
		reason = tostring(reason or "KynxYY"),
		sentAt = os.time(),
	})
end

-- ============================================================
-- USER LOGS  (defined before BanAsync which calls logUserAction)
-- ============================================================
logUserAction = function(userId, action, reason)
	local entry = {
		userid    = userId,
		action    = action,
		reason    = reason,
		timestamp = os.time(),
		date      = os.date("%Y-%m-%d %H:%M:%S"),
	}
	pcall(function()
		local key  = "logs_" .. tostring(userId)
		local logs = safeDataStoreOperation(UserLogsStore, "get", key) or {}
		logs[#logs + 1] = entry
		if #logs > 100 then table.remove(logs, 1) end
		safeDataStoreOperation(UserLogsStore, "set", key, logs)
	end)
	pcall(function()
		safeDataStoreOperation(UserLogsStore, "update", "global_logs", function(gl)
			if type(gl) ~= "table" then gl = {} end
			gl[#gl + 1] = entry
			if #gl > 1000 then table.remove(gl, 1) end
			return gl
		end)
	end)
	safeLog("Action: " .. action .. " | UserId:" .. tostring(userId) .. " | " .. tostring(reason))
end

local function getUserLogs(userId, limit)
	userId = tonumber(userId) or 0
	limit  = tonumber(limit)  or 50
	local ok, result = pcall(function()
		local logs = safeDataStoreOperation(UserLogsStore, "get", "logs_" .. tostring(userId)) or {}
		table.sort(logs, function(a, b) return (a.timestamp or 0) > (b.timestamp or 0) end)
		if #logs > limit then
			local out = {}
			for i = 1, limit do out[i] = logs[i] end
			return out
		end
		return logs
	end)
	return ok and result or {}
end

local function getServerLogs(limit)
	limit = tonumber(limit) or 50
	local ok, result = pcall(function()
		local logs = safeDataStoreOperation(UserLogsStore, "get", "global_logs") or {}
		table.sort(logs, function(a, b) return (a.timestamp or 0) > (b.timestamp or 0) end)
		if #logs > limit then
			local out = {}
			for i = 1, limit do out[i] = logs[i] end
			return out
		end
		return logs
	end)
	return ok and result or {}
end

-- ============================================================
-- PLAYER NOTES
-- ============================================================
getPlayerNotes = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return {} end
	local ok, result = pcall(function()
		return safeDataStoreOperation(PlayerNotesStore, "get", "notes_" .. tostring(userId)) or {}
	end)
	return ok and result or {}
end

local function addPlayerNote(userId, note, executor)
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	local ok, err = pcall(function()
		local key   = "notes_" .. tostring(userId)
		local notes = safeDataStoreOperation(PlayerNotesStore, "get", key) or {}
		notes[#notes + 1] = {
			note      = tostring(note     or ""),
			executor  = tostring(executor or "System"),
			timestamp = os.time(),
			date      = os.date("%Y-%m-%d %H:%M:%S"),
		}
		safeDataStoreOperation(PlayerNotesStore, "set", key, notes)
	end)
	if ok then return true end
	safeLog("Add note failed: " .. tostring(err), "ERROR")
	return false
end

local function clearPlayerNotes(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	local ok, err = pcall(function()
		safeDataStoreOperation(PlayerNotesStore, "remove", "notes_" .. tostring(userId))
	end)
	if ok then return true end
	safeLog("Clear notes failed: " .. tostring(err), "ERROR")
	return false
end

-- ============================================================
-- BAN ASYNC  (all dependencies now defined above)
-- ============================================================
BanAsync = function(userId, reason, executor, username, skipLinked, duration, forceOverwrite)
	local timestamp = os.time()
	userId    = tonumber(userId)   or 0
	reason    = tostring(reason    or "KynxYY")
	executor  = tostring(executor  or "System")
	username  = tostring(username  or "Unknown")
	duration  = tonumber(duration) or -1

	if userId == 0 and username ~= "Unknown" and username ~= "" then
		local found = tbl.find(Players:GetPlayers(), function(p)
			return string.lower(p.Name) == string.lower(username)
		end)
		if found then userId = found.UserId; username = found.Name end
	end
	if userId == 0 then safeLog("BanAsync: invalid UserId", "ERROR"); return false end

	if isWhitelisted(userId) then
		safeLog("[Whitelist] Ban blocked for " .. userId, "WARN")
		sendAlert("WARN", "Ban attempt on whitelisted player",
			"UserId: " .. userId .. " | By: " .. executor)
		return false
	end

	local existingPCBan, existingPCData = checkPCBan(userId)
	if existingPCBan and existingPCData and not forceOverwrite then
		safeLog("[BanAsync] UserId " .. userId .. " already permbanned — use forceOverwrite=true", "WARN")
		return false
	end

	reason = stripBanPrefixes(reason)
	if #reason > 300 then reason = reason:sub(1, 297) .. "..." end

	local isTimed      = duration > 0
	local successCount = 0

	if not skipLinked and not isFalsePositiveBan(reason) then
		tbl.each(getLinkedAccounts(userId), function(linked)
			local lid = linked.userId or linked
			if lid ~= userId then
				local lr = "Alt account of banned user (Main ID: " .. userId .. ") | " .. stripBanPrefixes(reason)
				if #lr > 300 then lr = lr:sub(1, 297) .. "..." end
				BanAsync(lid, lr, executor, "Linked Account", true, duration, forceOverwrite)
			end
		end)
	end

	if isOfficialBanAPIAvailable() then
		OfficialBanAsync(userId, isTimed and (duration * 86400) or -1,
			"Device ban: " .. reason, "PC Ban | Reason: " .. reason, false)
	end

	if not isTimed then
		local _, e = safeDataStoreOperation(PCBanStore, "set", tostring(userId), {
			timestamp = timestamp, reason = reason, executor = executor,
			username  = username, banType = "pc",
		})
		if not e then successCount = successCount + 1 end
	end

	local _, e2 = safeDataStoreOperation(BanStore, "set", tostring(userId), {
		timestamp = timestamp,
		duration  = isTimed and duration or -1,
		reason    = reason,
		banType   = isTimed and "timed" or "pc",
	})
	if not e2 then successCount = successCount + 1 end

	saveToAllBansList(userId, {
		timestamp = timestamp,
		duration  = isTimed and duration or -1,
		reason    = reason,
		username  = username,
		executor  = executor,
		banType   = isTimed and "timed" or "pc",
	})

	saveToBanHistory(userId, {
		action   = isTimed and "timed_ban" or "ban",
		reason   = reason, executor = executor,
		username = username,
		banType  = isTimed and "timed" or "pc",
		duration = duration,
	})

	local player = Players:GetPlayerByUserId(userId)
	if player then
		local msg = isTimed
			and string.format("[ KynxYY ]\nYou are banned for %d day(s).\nReason: %s", duration, reason)
			or  string.format("[ KynxYY ]\nYour device is permanently banned.\nReason: %s", reason)
		safeKickPlayer(player, msg)
	end

	logUserAction(userId, isTimed and ("timed_ban_" .. duration .. "d") or "pc_ban", reason)
	safeLog(string.format("Ban — UserId:%d | %s | %s",
		userId, isTimed and (duration .. "d") or "permanent", reason))
	pcall(function()
		alertBanExecuted(userId, username, reason,
			isTimed and ("Timed Ban (" .. duration .. "d)") or "PC Ban", executor)
	end)

	if successCount > 0 then
		pcall(function() broadcastBanToServers(userId, reason, isTimed and "timed" or "pc") end)
	end

	return successCount > 0
end

banAllLinkedAccounts = function(userId, reason, executor, username)
	userId = tonumber(userId) or 0
	if userId == 0 then return 0 end
	local count = 0
	tbl.each(getLinkedAccounts(userId), function(linked)
		local lid = tonumber(linked.userId or linked) or 0
		if lid ~= 0 and lid ~= userId then
			local lr = "Alt account of banned user (Main ID: " .. userId .. ") | " .. tostring(reason or "KynxYY")
			if #lr > 300 then lr = lr:sub(1, 297) .. "..." end
			if BanAsync(lid, lr, executor, "Linked Account", true, nil, true) then count = count + 1 end
		end
	end)
	return count
end

-- ============================================================
-- TEMP BAN  (defined before BanAsyncAll which calls checkTempBan)
-- ============================================================
checkTempBan = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return false, nil end
	local data = safeDataStoreOperation(TempBanStore, "get", tostring(userId))
	if not data or type(data) ~= "table" then return false, nil end
	if data.firstKickTime ~= nil then return false, nil end
	if os.time() >= (data.expiresAt or 0) then
		safeDataStoreOperation(TempBanStore, "remove", tostring(userId))
		removeFromAllBansList(userId)
		return false, nil
	end
	return true, data
end

TempBanAsync = function(userId, durationSeconds, reason, executor, username)
	userId          = tonumber(userId)          or 0
	durationSeconds = tonumber(durationSeconds) or 3600
	reason          = tostring(reason           or "KynxYY")
	executor        = tostring(executor         or "System")
	username        = tostring(username         or "Unknown")

	if userId == 0 then return false end
	if isWhitelisted(userId) then return false end

	reason = stripBanPrefixes(reason)
	if #reason > 300 then reason = reason:sub(1, 297) .. "..." end

	local expiresAt = os.time() + durationSeconds
	safeDataStoreOperation(TempBanStore, "set", tostring(userId), {
		timestamp = os.time(), expiresAt = expiresAt, duration = durationSeconds,
		reason = reason, executor = executor, username = username, banType = "temp",
	})
	saveToAllBansList(userId, {
		timestamp = os.time(),
		duration  = math.ceil(durationSeconds / 86400),
		reason    = reason, username = username, executor = executor, banType = "temp",
	})

	local player = Players:GetPlayerByUserId(userId)
	if player then
		safeKickPlayer(player,
			"[ KynxYY ]\nYou are temporarily banned for "
				.. math.ceil(durationSeconds / 60) .. " minute(s).\nReason: " .. reason)
	end

	logUserAction(userId, "temp_ban", reason)
	safeLog("TempBan — UserId:" .. userId .. " | " .. durationSeconds .. "s")
	return true
end

-- ============================================================
-- BAN ASYNC ALL  (checkTempBan now defined above)
-- ============================================================
BanAsyncAll = function(userId, reason, executor, username)
	userId   = tonumber(userId)   or 0
	reason   = tostring(reason    or "KynxYY")
	executor = tostring(executor  or "System")
	username = tostring(username  or "Unknown")

	if userId == 0 then return { success = false, message = "Invalid UserId" } end
	if isWhitelisted(userId) then
		return { success = false, message = "UserId " .. userId .. " is whitelisted" }
	end

	reason = stripBanPrefixes(reason)
	if #reason > 300 then reason = reason:sub(1, 297) .. "..." end

	local ts  = os.time()
	local res = {
		userId = userId, username = username, reason = reason, executor = executor,
		timestamp = ts, pcBan = false, normalBan = false, officialBan = false,
		tempBanCleared = false, linkedBanned = 0, playerKicked = false, success = false,
	}

	local isTempBanned, _ = checkTempBan(userId)
	if isTempBanned then
		safeDataStoreOperation(TempBanStore, "remove", tostring(userId))
		res.tempBanCleared = true
	end

	local _, e1 = safeDataStoreOperation(PCBanStore, "set", tostring(userId), {
		timestamp = ts, reason = reason, executor = executor, username = username, banType = "pc",
	})
	res.pcBan = not e1

	local _, e2 = safeDataStoreOperation(BanStore, "set", tostring(userId), {
		timestamp = ts, duration = -1, reason = reason, banType = "pc",
	})
	res.normalBan = not e2

	if isOfficialBanAPIAvailable() then
		local ok = OfficialBanAsync(userId, -1,
			"Permanently banned: " .. reason,
			"Full ban by " .. executor .. " | Reason: " .. reason, false)
		res.officialBan = ok == true
	end

	saveToAllBansList(userId, {
		timestamp = ts, duration = -1, reason = reason,
		username = username, executor = executor, banType = "pc",
	})

	if not isFalsePositiveBan(reason) then
		tbl.each(getLinkedAccounts(userId), function(linked)
			local lid = linked.userId or linked
			if lid ~= userId then
				local lr = "Alt account of banned user (Main ID: " .. userId .. ") | " .. stripBanPrefixes(reason)
				if #lr > 300 then lr = lr:sub(1, 297) .. "..." end
				if BanAsync(lid, lr, executor, "Linked Account", true, nil, true) then
					res.linkedBanned = res.linkedBanned + 1
				end
			end
		end)
	end

	local player = Players:GetPlayerByUserId(userId)
	if player then
		safeKickPlayer(player, "[ KynxYY ]\nYour device is permanently banned.\nReason: " .. reason)
		res.playerKicked = true
	end

	logUserAction(userId, "full_ban", reason)
	saveToBanHistory(userId, {
		action = "full_ban", reason = reason, executor = executor,
		username = username, banType = "pc", duration = -1,
	})
	pcall(function() alertBanExecuted(userId, username, reason, "Full Ban", executor) end)

	res.success = res.pcBan or res.normalBan or res.officialBan
	if res.success then pcall(function() broadcastBanToServers(userId, reason, "pc") end) end
	return res
end

-- ============================================================
-- NORMAL BAN
-- ============================================================
NormalBanAsync = function(userId, duration, reason, executor, username, forceOverwrite)
	local ts = os.time()
	userId   = tonumber(userId)   or 0
	duration = tonumber(duration) or -1
	reason   = tostring(reason    or "KynxYY")
	executor = tostring(executor  or "System")
	username = tostring(username  or "Unknown")

	if userId == 0 then return false end
	if isWhitelisted(userId) then return false end

	local existingPCBan, existingPCData = checkPCBan(userId)
	if existingPCBan and existingPCData and duration == -1 and not forceOverwrite then
		safeLog("[NormalBanAsync] UserId " .. userId .. " already permbanned", "WARN")
		return false
	end

	reason = stripBanPrefixes(reason)
	if #reason > 300 then reason = reason:sub(1, 297) .. "..." end

	if isOfficialBanAPIAvailable() then
		OfficialBanAsync(userId, duration == -1 and -1 or (duration * 86400),
			reason, "Duration: " .. duration .. "d | Reason: " .. reason, true)
	end

	if duration == -1 then
		safeDataStoreOperation(PCBanStore, "set", tostring(userId), {
			timestamp = ts, reason = reason, executor = executor,
			username  = username, banType = "pc",
		})
	end

	local _, err = safeDataStoreOperation(BanStore, "set", tostring(userId), {
		timestamp = ts, duration = duration, reason = reason, banType = "normal",
	})

	saveToAllBansList(userId, {
		timestamp = ts, duration = duration, reason = reason,
		username  = username, executor = executor, banType = "normal",
	})

	saveToBanHistory(userId, {
		action   = duration == -1 and "ban" or "timed_ban",
		reason   = reason, executor = executor, username = username,
		banType  = duration == -1 and "normal" or "timed", duration = duration,
	})

	local player = Players:GetPlayerByUserId(userId)
	if player then
		local msg = duration == -1
			and "[ KynxYY ]\nYou are permanently banned.\nReason: " .. reason
			or  "[ KynxYY ]\nYou are banned for " .. duration .. " day(s).\nReason: " .. reason
		safeKickPlayer(player, msg)
	end

	logUserAction(userId, "ban", reason)
	safeLog("NormalBan — UserId:" .. userId .. " | " .. (duration == -1 and "permanent" or duration .. "d"))
	pcall(function()
		alertBanExecuted(userId, username, reason,
			duration == -1 and "Permanent Ban" or "Temp Ban (" .. duration .. "d)", executor)
	end)
	if not err then
		pcall(function() broadcastBanToServers(userId, reason, duration == -1 and "normal" or "timed") end)
	end
	return not err
end

-- ============================================================
-- UNBAN
-- ============================================================
local function _unbanSingleUser(userId, executor, reason)
	userId   = tonumber(userId)   or 0
	executor = tostring(executor or "System")
	reason   = tostring(reason   or "Manual unban")
	if userId == 0 then return false, "Invalid UserId" end

	if isWhitelisted(userId) then
		return true, "UserId " .. userId .. " is whitelisted (already unbanned)"
	end

	if isOfficialBanAPIAvailable() then
		pcall(function() Players:UnbanAsync({ UserIds = { userId }, ApplyToUniverse = true }) end)
	end

	safeDataStoreOperation(PCBanStore,   "remove", tostring(userId))
	safeDataStoreOperation(BanStore,     "remove", tostring(userId))
	safeDataStoreOperation(TempBanStore, "remove", tostring(userId))
	removeFromAllBansList(userId)

	pcall(function()
		saveToBanHistory(userId, {
			action   = "unban", reason = reason, executor = executor,
			username = "Unknown", banType = "unban", duration = 0,
		})
	end)

	local player = Players:GetPlayerByUserId(userId)
	if player and PersonalMessageEvent then
		pcall(function()
			PersonalMessageEvent:FireClient(player,
				"[ KynxYY ]\nYour ban has been lifted.\nReason: " .. reason)
		end)
	end

	logUserAction(userId, "unban", "By: " .. executor .. " | " .. reason)
	safeLog("[Unban] UserId:" .. userId .. " | By:" .. executor)
	pcall(function() broadcastUnbanToServers(userId) end)

	return true, "UserId " .. userId .. " unbanned"
end

NormalUnbanAsync = function(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	if isOfficialBanAPIAvailable() then
		pcall(function() Players:UnbanAsync({ UserIds = { userId }, ApplyToUniverse = true }) end)
	end
	safeDataStoreOperation(BanStore, "remove", tostring(userId))
	removeFromAllBansList(userId)
	logUserAction(userId, "unban", "NormalUnbanAsync")
	return true
end

UnbanAsync = function(userId, executor, reason, options)
	executor = tostring(executor or "System")
	reason   = tostring(reason   or "Manual unban")
	options  = type(options) == "table" and options or {}

	local resolvedId = tonumber(userId) or 0
	if resolvedId == 0 then
		local nameStr = tostring(userId or "")
		if nameStr ~= "" and nameStr ~= "0" then
			local found = tbl.find(Players:GetPlayers(), function(p)
				return string.lower(p.Name) == string.lower(nameStr)
			end)
			if found then resolvedId = found.UserId end
		end
		if resolvedId == 0 then return false, "Invalid UserId or player not online" end
	end

	local ok, msg = _unbanSingleUser(resolvedId, executor, reason)

	if options.unbanLinked ~= false then
		local linkedCount = 0
		tbl.each(getLinkedAccounts(resolvedId), function(entry)
			local lid = type(entry) == "table" and entry.userId or entry
			if lid and lid ~= resolvedId then
				local lok, _ = _unbanSingleUser(lid, executor,
					"Linked account of unbanned UserId " .. resolvedId)
				if lok then linkedCount = linkedCount + 1 end
			end
		end)
		if linkedCount > 0 then msg = msg .. " (+" .. linkedCount .. " linked)" end
	end

	return ok, msg
end

-- FIX: alias assigned right after UnbanAsync is defined
unBanAsync = UnbanAsync

UnbanAsyncList = function(userIdList, executor, reason)
	if type(userIdList) ~= "table" or #userIdList == 0 then
		return false, "Invalid or empty list"
	end
	executor = tostring(executor or "System")
	reason   = tostring(reason   or "Mass unban")
	local success, failed, results = 0, 0, {}
	tbl.each(userIdList, function(uid)
		local ok2, msg = _unbanSingleUser(tonumber(uid) or 0, executor, reason)
		results[#results + 1] = { userId = uid, success = ok2, message = msg }
		if ok2 then success = success + 1 else failed = failed + 1 end
		task.wait(0.1)
	end)
	safeLog("[UnbanList] Done — " .. success .. " unbanned, " .. failed .. " failed", "INFO")
	return true, { total = #userIdList, success = success, failed = failed, results = results }
end

-- ============================================================
-- CROSS SERVER KICK
-- ============================================================
crossServerKick = function(userId, reason)
	userId = tonumber(userId) or 0
	if userId == 0 then return false end
	if isWhitelisted(userId) then return false end
	local player = Players:GetPlayerByUserId(userId)
	if player then
		safeKickPlayer(player, "[ KynxYY ]\nYou have been kicked.\nReason: " .. tostring(reason))
	end
	broadcastKickToServers(userId, reason)
	logUserAction(userId, "cross_server_kick", tostring(reason))
	return true
end

-- ============================================================
-- FALSE-POSITIVE CLEANUP
-- ============================================================
cleanupFalsePositiveBans = function()
	task.spawn(function()
		task.wait(2)
		pcall(function()
			local list = safeDataStoreOperation(AllBansStore, "get", "all_bans_list") or {}
			if type(list) ~= "table" then return end
			local removed, idx = 0, 0
			tbl.each(list, function(userId)
				idx = idx + 1
				pcall(function()
					local doRemove = false
					local pcData = safeDataStoreOperation(PCBanStore, "get", tostring(userId))
					if pcData and isFalsePositiveBan(pcData.reason) then
						safeDataStoreOperation(PCBanStore, "remove", tostring(userId))
						doRemove = true; removed = removed + 1
					end
					local banData = safeDataStoreOperation(BanStore, "get", tostring(userId))
					if banData and isFalsePositiveBan(banData.reason) then
						safeDataStoreOperation(BanStore, "remove", tostring(userId))
						doRemove = true; removed = removed + 1
					end
					if doRemove then
						safeDataStoreOperation(AllBansStore, "remove", "ban_" .. tostring(userId))
						removeFromAllBansList(userId)
						if isOfficialBanAPIAvailable() then
							pcall(function()
								Players:UnbanAsync({ UserIds = { userId }, ApplyToUniverse = true })
							end)
						end
					end
				end)
				if idx % 10 == 0 then task.wait(0.5) end
			end)
			if removed > 0 then
				safeLog("[FPCleanup] Removed " .. removed .. " false-positive ban(s)", "INFO")
			end
		end)
	end)
end

-- ============================================================
-- ASSET BLACKLIST
-- ============================================================
local BlacklistedAssets = {}
local BlacklistKeys     = {}

local function loadAssetBlacklist()
	local ok, err = pcall(function()
		local keys = safeDataStoreOperation(AssetBlacklistStore, "get", "blacklist_keys") or {}
		BlacklistKeys     = {}
		BlacklistedAssets = {}
		tbl.each(keys, function(rawId)
			local norm = normalizeAssetId(rawId)
			if norm then
				BlacklistedAssets[norm] = true
				BlacklistKeys[#BlacklistKeys + 1] = norm
			end
		end)
		safeDataStoreOperation(AssetBlacklistStore, "set", "blacklist_keys", BlacklistKeys)
		safeLog("Loaded " .. #BlacklistKeys .. " blacklisted assets", "INFO")
	end)
	if not ok then safeLog("Asset blacklist load failed: " .. tostring(err), "ERROR") end
end

isAssetBlacklisted = function(assetId)
	local norm = normalizeAssetId(tostring(assetId or ""))
	if not norm then return false end
	return BlacklistedAssets[norm] == true
end

local function addAssetToBlacklist(assetId, executor)
	local norm = normalizeAssetId(tostring(assetId or ""))
	if not norm then return false, "Invalid asset ID" end
	if isAssetBlacklisted(norm) then return false, "Asset " .. norm .. " already blacklisted" end
	local valid, info = validateAssetId(norm)
	local ok, err = pcall(function()
		safeDataStoreOperation(AssetBlacklistStore, "set", "asset_" .. norm, {
			blacklisted = true, assetId = norm, executor = executor or "System",
			timestamp   = os.time(), date = os.date("%Y-%m-%d %H:%M:%S"),
			validated   = valid,
			assetName   = (type(info) == "table" and info.Name) or "Unknown",
		})
		if not tbl.contains(BlacklistKeys, norm) then BlacklistKeys[#BlacklistKeys + 1] = norm end
		safeDataStoreOperation(AssetBlacklistStore, "set", "blacklist_keys", BlacklistKeys)
		BlacklistedAssets[norm] = true
	end)
	if ok then safeLog("Asset blacklisted: " .. norm); return true end
	safeLog("Failed to blacklist: " .. tostring(err), "ERROR")
	return false, err
end

local function removeAssetFromBlacklist(assetId, executor)
	local norm = normalizeAssetId(tostring(assetId or ""))
	if not norm then return false, "Invalid asset ID" end
	if not isAssetBlacklisted(norm) then return false, "Asset not blacklisted" end
	local ok, err = pcall(function()
		safeDataStoreOperation(AssetBlacklistStore, "remove", "asset_" .. norm)
		BlacklistKeys = tbl.filter(BlacklistKeys, function(id) return id ~= norm end)
		safeDataStoreOperation(AssetBlacklistStore, "set", "blacklist_keys", BlacklistKeys)
		BlacklistedAssets[norm] = nil
	end)
	if ok then safeLog("Asset unblacklisted: " .. norm); return true end
	return false, err
end

local function getAllBlacklistedAssets() return tbl.keys(BlacklistedAssets) end

local function getBlacklistedAssetsWithInfo()
	local out = {}
	tbl.each(BlacklistKeys, function(id)
		local data = safeDataStoreOperation(AssetBlacklistStore, "get", "asset_" .. tostring(id))
		if data then out[#out + 1] = data end
	end)
	return out
end

local function clearAllBlacklistedAssets()
	local count = 0
	local ok, err = pcall(function()
		tbl.each(BlacklistKeys, function(id)
			local _, e = safeDataStoreOperation(AssetBlacklistStore, "remove", "asset_" .. tostring(id))
			if not e then count = count + 1 end
		end)
		BlacklistKeys     = {}
		BlacklistedAssets = {}
		safeDataStoreOperation(AssetBlacklistStore, "set", "blacklist_keys", {})
	end)
	if ok then return true, count .. " assets cleared" end
	return false, err
end

-- ============================================================
-- ASSET MONITORING  (BanAsync now defined above)
-- ============================================================
local function monitorPlayerAssets(player)
	if not player or not player.Character then return end
	if isWhitelisted(player.UserId) then return end
	local userId = player.UserId

	local function checkItem(item)
		local assetId = tostring(item:GetAttribute("AssetId") or "")
		local norm    = normalizeAssetId(assetId)
		if norm and isAssetBlacklisted(norm) then
			safeLog("[AssetMonitor] Banned asset " .. norm .. " on " .. player.Name, "WARN")
			pcall(function() item:Destroy() end)
			BanAsync(userId, "Equipping blacklisted asset: " .. norm, "Asset Monitor", player.Name)
			return true
		end
		if item:IsA("Script") or item:IsA("LocalScript") or item:IsA("ModuleScript") then
			local src = ""
			pcall(function() src = item.Source end)
			local candidates = extractPossibleAssetIds(src)
			local found = tbl.find(candidates, function(id) return isAssetBlacklisted(id) end)
			if found then
				safeLog("[AssetMonitor] Banned asset in script: " .. found .. " | " .. player.Name, "WARN")
				pcall(function() item.Parent:Destroy() end)
				BanAsync(userId, "Script contains blacklisted asset: " .. found, "Asset Monitor", player.Name)
				return true
			end
		end
		return false
	end

	local backpack = player:FindFirstChild("Backpack")
	if backpack then
		tbl.each(backpack:GetChildren(), function(item) pcall(function() checkItem(item) end) end)
	end
	if player.Character then
		tbl.each(player.Character:GetDescendants(), function(part)
			pcall(function()
				if part:IsA("Tool") or part:IsA("HopperBin")
					or part:IsA("Script") or part:IsA("LocalScript") or part:IsA("ModuleScript")
				then
					checkItem(part)
				end
			end)
		end)
	end
end

local function setupAssetMonitoring()
	Players.PlayerAdded:Connect(function(player)
		task.wait(1)
		monitorPlayerAssets(player)
		local backpack = player:FindFirstChild("Backpack")
		if backpack then
			backpack.ChildAdded:Connect(function()
				task.wait(0.5); monitorPlayerAssets(player)
			end)
		end
		player.CharacterAdded:Connect(function()
			task.wait(0.5); monitorPlayerAssets(player)
		end)
	end)
end

-- ============================================================
-- PLAYER INFO
-- ============================================================
local function getPlayerInfo(userId)
	userId = tonumber(userId) or 0
	if userId == 0 then return nil end
	local isPCBanned,  pcBanData  = checkPCBan(userId)
	local isTempBanned, tempData  = checkTempBan(userId)
	local normalBanData            = safeDataStoreOperation(BanStore, "get", tostring(userId))
	local notes                    = getPlayerNotes(userId)
	local linked                   = getLinkedAccounts(userId)
	local player                   = Players:GetPlayerByUserId(userId)
	return {
		userId        = userId,
		username      = player and player.Name or "Offline",
		accountAge    = player and player.AccountAge or nil,
		isOnline      = player ~= nil,
		isPCBanned    = isPCBanned,   pcBanData   = pcBanData,
		isTempBanned  = isTempBanned, tempBanData = tempData,
		isNormBanned  = normalBanData ~= nil, normBanData = normalBanData,
		notesCount    = #notes, notes = notes,
		linkedCount   = #linked, linkedAccounts = linked,
		isWhitelisted = isWhitelisted(userId),
		fetchedAt     = os.date("%Y-%m-%d %H:%M:%S"),
	}
end

local function exportBansJSON()
	local ok, encoded = pcall(function()
		return HttpService:JSONEncode({
			exportedAt = os.date("%Y-%m-%d %H:%M:%S"),
			version    = KYNXYY_VERSION,
			bans       = getAllBans(),
		})
	end)
	return ok and encoded or "{}"
end

-- ============================================================
-- BROADCAST TO PLAYER
-- FIX: was returning false always — ok branch never returned true
-- ============================================================
local function broadcastToPlayer(userId, message)
	userId  = tonumber(userId) or 0
	message = tostring(message or "")
	if userId == 0 or message == "" then return false end
	local player = Players:GetPlayerByUserId(userId)
	if not player then return false end
	if not PersonalMessageEvent then return false end
	local ok, err = pcall(function() PersonalMessageEvent:FireClient(player, message) end)
	if ok then
		logUserAction(userId, "personal_message", message)
		return true   -- FIX: was missing this return
	end
	safeLog("Broadcast to " .. userId .. " failed: " .. tostring(err), "WARN")
	return false
end

-- ============================================================
-- API REQUEST HANDLER
-- ============================================================
local function handleAPIRequest(endpoint, data, executor)
	local command      = data.command  or ""
	local userId       = tonumber(data.userid or data.userId or 0)
	local reason       = tostring(data.reason  or "KynxYY")
	local username     = tostring(data.username or "")
	local assetId      = tostring(data.asset_id or data.assetId or "")
	local note         = tostring(data.note     or "")
	local duration     = tonumber(data.duration or -1)
	local message      = tostring(data.message  or "")
	local targetUserId = tonumber(data.target_userid or data.targetUserId or 0)
	local durationSecs = tonumber(data.duration_seconds or 3600)
	local forceOW      = data.forceOverwrite == true

	safeLog("API: " .. endpoint .. " | cmd:" .. command .. " | userId:" .. tostring(userId))

	local response = { success = false }

	if endpoint == "/send_command" then
		command = string.lower(tostring(command))

		if command == "pcban" and userId > 0 then
			response.success = BanAsync(userId, reason, executor, username, false, nil, forceOW)

		elseif command == "banall" and userId > 0 then
			local r = BanAsyncAll(userId, reason, executor, username)
			response.success = r.success; response.details = r

		elseif command == "ban" and userId > 0 then
			response.success = NormalBanAsync(userId, duration, reason, executor, username, forceOW)

		elseif command == "tempban" and userId > 0 then
			response.success = TempBanAsync(userId, durationSecs, reason, executor, username)

		elseif command == "unpcban" and userId > 0 then
			local ok, msg = _unbanSingleUser(userId, executor or "System", "PC unban")
			response.success = ok; response.message = msg

		elseif command == "unban" and userId > 0 then
			response.success = NormalUnbanAsync(userId)

		elseif command == "unbanall" and userId > 0 then
			local ok, msg = UnbanAsync(userId, executor or "System", reason)
			response.success = ok; response.message = msg

		elseif command == "unbanbyname" and username ~= "" then
			local ok, msg = UnbanAsync(username, executor or "System", reason)
			response.success = ok; response.message = msg

		elseif command == "unbanlinked" and userId > 0 then
			local ok, msg = UnbanAsync(userId, executor or "System", reason, { unbanLinked = true })
			response.success = ok; response.message = msg

		elseif command == "unbanlist" then
			local list = data.userids or data.userIds or data.list or {}
			if type(list) ~= "table" or #list == 0 then
				response.success = false; response.message = "No userId list provided"
			else
				local ok, result = UnbanAsyncList(list, executor or "System", reason)
				response.success = ok; response.result = result
			end

		elseif command == "crossserverkick" and userId > 0 then
			response.success = crossServerKick(userId, reason)

		elseif command == "kick" and userId > 0 then
			local player = Players:GetPlayerByUserId(userId)
			if player then
				safeKickPlayer(player, "[ KynxYY ]\nYou have been kicked.\nReason: " .. reason)
				logUserAction(userId, "kick", reason)
				response.success = true
			else
				response.success = false; response.message = "Player not online"
			end

		elseif command == "kickall" then
			local kicked  = 0
			local kickMsg = "[ KynxYY ]\nServer maintenance. " .. (reason ~= "KynxYY" and reason or "")
			tbl.each(Players:GetPlayers(), function(p)
				pcall(function()
					safeKickPlayer(p, kickMsg)
					logUserAction(p.UserId, "kickall", reason)
					kicked = kicked + 1
				end)
			end)
			response.success = true; response.kicked = kicked
			safeLog("[KickAll] Kicked " .. kicked .. " | By: " .. tostring(executor), "WARN")

		elseif command == "whitelist" and userId > 0 then
			local wlExec = tostring(executor or data.executor or "Discord Bot")
			local ok, msg = addToWhitelist(userId, wlExec)
			response.success = ok; response.status = ok and "added" or "error"; response.message = msg

		elseif command == "unwhitelist" and userId > 0 then
			local wlExec = tostring(executor or data.executor or "Discord Bot")
			local ok, msg = removeFromWhitelist(userId, wlExec)
			response.success = ok; response.status = ok and "removed" or "error"; response.message = msg

		elseif command == "getwhitelist" then
			local list = getWhitelistAll()
			local ids  = {}
			tbl.each(list, function(e) ids[#ids + 1] = e.userId end)
			response.success        = true
			response.whitelist      = ids
			response.whitelist_full = list
			response.count          = #list

		elseif command == "execute" then
			local code = tostring(data.code or message or "")
			if code == "" then
				response.success = false
				response.message = "No code provided"
			else
				local output = {}
				local oldPrint = print
				print = function(...)
					local parts = {}
					for i = 1, select("#", ...) do
						parts[#parts + 1] = tostring(select(i, ...))
					end
					output[#output + 1] = table.concat(parts, "\t")
					oldPrint(...)
				end
				local fn, compileErr = loadstring(code)
				if not fn then
					print = oldPrint
					response.success = false
					response.message = "Compile error: " .. tostring(compileErr)
				else
					local ok, runErr = pcall(fn)
					print = oldPrint
					if ok then
						response.success = true
						response.status  = "OK"
						response.output  = table.concat(output, "\n")
					else
						response.success = false
						response.message = "Runtime error: " .. tostring(runErr)
						response.output  = table.concat(output, "\n")
					end
				end
				logUserAction(0, "execute_code", code:sub(1, 200))
				safeLog("[Execute] By:" .. tostring(executor) .. " | " .. (response.message or "OK"), "WARN")
			end

		elseif command == "announce" and message ~= "" then
			pcall(function() AnnouncementEvent:FireAllClients(message) end)
			logUserAction(0, "announce", message)
			response.success = true

		elseif command == "broadcast" and message ~= "" then
			pcall(function() BroadcastEvent:FireAllClients(message) end)
			logUserAction(0, "broadcast", message)
			response.success = true

		elseif command == "warn" and userId > 0 then
			local player = Players:GetPlayerByUserId(userId)
			if player then
				if PersonalMessageEvent then
					pcall(function()
						PersonalMessageEvent:FireClient(player,
							"[ KynxYY ]\nYou have been warned.\nReason: " .. reason)
					end)
				end
				logUserAction(userId, "warn", reason)
				response.success = true
			else
				response.success = false; response.message = "Player not online"
			end

		elseif command == "shutdown" then
			pcall(function() ShutdownEvent:FireAllClients("Server is shutting down...") end)
			logUserAction(0, "shutdown", "Shutdown by " .. tostring(executor))
			task.wait(1)
			tbl.each(Players:GetPlayers(), function(p)
				safeKickPlayer(p, "[ KynxYY ]\nServer is shutting down.")
			end)
			response.success = true

		elseif command == "restart" then
			pcall(function() BroadcastEvent:FireAllClients("Server is restarting...") end)
			logUserAction(0, "restart", "Restart by " .. tostring(executor))
			task.wait(1)
			tbl.each(Players:GetPlayers(), function(p)
				safeKickPlayer(p, "[ KynxYY ]\nServer is restarting. Please rejoin.")
			end)
			response.success = true

		elseif command == "addnote" and userId > 0 and note ~= "" then
			response.success = addPlayerNote(userId, note, executor)

		elseif command == "cleannotes" and userId > 0 then
			response.success = clearPlayerNotes(userId)

		elseif command == "playerinfo" and userId > 0 then
			response.success = true; response.info = getPlayerInfo(userId)

		elseif command == "exportbans" then
			response.success = true; response.json = exportBansJSON()

		elseif command == "pmsg" and userId > 0 and message ~= "" then
			response.success = broadcastToPlayer(userId, message)

		elseif command == "link_accounts" and userId > 0 and targetUserId > 0 then
			linkAccounts(userId, targetUserId, "Manual link by " .. tostring(executor))
			response.success = true; response.message = "Accounts linked"

		elseif command == "ban_linked" and userId > 0 then
			local count = banAllLinkedAccounts(userId, reason, executor, username)
			response.success = count > 0; response.message = "Banned " .. count .. " linked accounts"

		elseif command == "ban_history" and userId > 0 then
			response.success = true; response.history = getBanHistory(userId)

		elseif command == "ban_by_name" and username ~= "" and username ~= "KynxYY" then
			local found = tbl.find(Players:GetPlayers(), function(p)
				return string.lower(p.Name) == string.lower(tostring(username))
			end)
			if found then
				response.success = BanAsync(found.UserId, reason, executor, found.Name,
					false, tonumber(data.duration) or -1, forceOW)
				response.message = response.success and "Banned " .. found.Name or "Ban failed"
			else
				response.success = false; response.message = "Player '" .. username .. "' not found online"
			end

		elseif command == "addalertadmin" and userId > 0 then
			response.success = addAlertAdmin(userId)

		elseif command == "removealertadmin" and userId > 0 then
			response.success = removeAlertAdmin(userId)

		elseif command == "getalertadmins" then
			response.success = true; response.admins = getAlertAdmins()

		elseif command == "setruntimeadmin" and userId > 0 then
			response.success = setRuntimeAdmin(userId, true)

		elseif command == "removeruntimeadmin" and userId > 0 then
			response.success = setRuntimeAdmin(userId, false)

		elseif command == "alert" and message ~= "" then
			alertCustom(reason ~= "KynxYY" and reason or "INFO", message,
				note ~= "" and note or "Sent by " .. tostring(executor))
			response.success = true

		elseif command == "check" then
			response.success     = true
			response.players     = #Players:GetPlayers()
			response.officialApi = isOfficialBanAPIAvailable()
			response.blacklisted = #getAllBlacklistedAssets()
			response.whitelisted = tbl.count(BanWhitelistCache)
		end

	-- ── endpoint routes ──────────────────────────────────────
	elseif endpoint == "/add_whitelist" then
		local wlId   = tonumber(data.userid or data.userId or 0)
		local wlExec = tostring(data.executor or executor or "Discord Bot")
		if wlId > 0 then
			local ok, msg = addToWhitelist(wlId, wlExec)
			response.success = ok; response.status = ok and "added" or "error"; response.message = msg
		else
			response.success = false; response.status = "error"; response.message = "Invalid UserId"
		end

	elseif endpoint == "/remove_whitelist" then
		local wlId   = tonumber(data.userid or data.userId or 0)
		local wlExec = tostring(data.executor or executor or "Discord Bot")
		if wlId > 0 then
			local ok, msg = removeFromWhitelist(wlId, wlExec)
			response.success = ok; response.status = ok and "removed" or "error"; response.message = msg
		else
			response.success = false; response.status = "error"; response.message = "Invalid UserId"
		end

	elseif endpoint == "/get_whitelist" then
		local list = getWhitelistAll()
		local ids  = {}
		tbl.each(list, function(e) ids[#ids + 1] = e.userId end)
		response.whitelist      = ids
		response.whitelist_full = list
		response.count          = #list
		response.success        = true

	elseif endpoint == "/clear_whitelist" then
		local list     = getWhitelistAll()
		local cleared  = 0
		local wlExec   = tostring(data.executor or "Discord Bot")
		tbl.each(list, function(entry)
			local uid = tonumber(entry.userId or 0)
			if uid > 0 then
				local ok2, _ = UnbanAsync(uid, wlExec, "Whitelist cleared by admin")
				if ok2 then cleared = cleared + 1 end
			end
		end)
		BanWhitelistCache = {}
		pcall(function() safeDataStoreOperation(BanWhitelistStore, "set", "whitelist_ids", {}) end)
		response.success = true
		response.cleared = cleared
		response.message = cleared .. " whitelisted users cleared and unbanned"
		safeLog("[Whitelist] Cleared " .. cleared .. " entries by " .. wlExec, "WARN")

	elseif endpoint == "/add_blacklist" and assetId ~= "" then
		response.success, response.message = addAssetToBlacklist(assetId, executor)

	elseif endpoint == "/remove_blacklist" and assetId ~= "" then
		response.success, response.message = removeAssetFromBlacklist(assetId, executor)

	elseif endpoint == "/clear_blacklist" then
		response.success, response.message = clearAllBlacklistedAssets()

	elseif endpoint == "/get_blacklist" then
		response.assets  = getBlacklistedAssetsWithInfo()
		response.success = true

	elseif string.find(endpoint, "/is_blacklisted/") then
		local pathId = string.match(endpoint, "/is_blacklisted/(%d+)")
		if pathId then
			response.blacklisted = isAssetBlacklisted(pathId)
			response.normalized  = normalizeAssetId(pathId)
			response.success     = true
		end

	elseif endpoint == "/get_bans" then
		response = { bans = getAllBans(), success = true }

	elseif endpoint == "/get_players" then
		local playerList = tbl.map(Players:GetPlayers(), function(p)
			return {
				username      = p.Name,
				userid        = p.UserId,
				accountAge    = p.AccountAge,
				isWhitelisted = isWhitelisted(p.UserId),
			}
		end)
		response.count   = #playerList
		response.players = playerList
		response.success = true

	elseif endpoint == "/user_logs" and userId > 0 then
		response = { logs = getUserLogs(userId, 50), success = true }

	elseif endpoint == "/get_logs" then
		response.logs    = getServerLogs(tonumber(data.lines or 10))
		response.success = true

	elseif endpoint == "/clear_commands" then
		response.cleared = data.cleared or 0
		response.success = true

	elseif endpoint == "/update_players" then
		response.count   = #Players:GetPlayers()
		response.success = true

	elseif endpoint == "/get_linked_accounts" and userId > 0 then
		response.linkedAccounts = getLinkedAccounts(userId)
		response.success        = true
	end

	return response
end

-- ============================================================
-- FETCH COMMANDS  HTTP
-- ============================================================
local function fetchCommandsHTTP()
	local response, err = safeHttpRequest(API_URL .. "/get_commands", "GET")
	if not response or response == "" then
		if err ~= HTTP_DISABLED then
			safeLog("Failed to fetch commands: " .. tostring(err), "WARN")
		end
		return 0
	end

	local ok, commands = pcall(function() return HttpService:JSONDecode(response) end)
	if not ok or not commands then
		safeLog("Failed to decode commands JSON", "WARN")
		return 0
	end

	local commandList, processed = {}, 0

	if commands.command then
		commandList[1] = commands
	elseif type(commands) == "table" then
		tbl.each(commands, function(cmd)
			if cmd and (cmd.command or cmd.Command) then
				commandList[#commandList + 1] = {
					command          = tostring(cmd.command          or cmd.Command    or ""),
					userid           = cmd.userid    or cmd.UserId   or cmd.userId,
					reason           = tostring(cmd.reason           or cmd.Reason     or "KynxYY"),
					executor         = tostring(cmd.executor         or cmd.Executor   or "System"),
					username         = tostring(cmd.username         or cmd.Username   or ""),
					duration         = cmd.duration,
					duration_seconds = cmd.duration_seconds or cmd.durationSeconds,
					message          = tostring(cmd.message          or cmd.Message    or ""),
					asset_id         = cmd.asset_id  or cmd.assetId,
					note             = tostring(cmd.note             or cmd.Note       or ""),
					target_userid    = cmd.target_userid or cmd.targetUserId,
					code             = cmd.code      or cmd.Code,
					action           = cmd.action    or cmd.Action,
					userids          = cmd.userids   or cmd.userIds,
					forceOverwrite   = cmd.forceOverwrite,
				}
			end
		end)
	end

	tbl.each(commandList, function(cmd)
		local cmdOk, cmdErr = pcall(function()
			local result = handleAPIRequest("/send_command", {
				command          = cmd.command,
				userid           = tonumber(cmd.userid),
				reason           = cmd.reason,
				duration         = cmd.duration,
				duration_seconds = cmd.duration_seconds,
				message          = cmd.message,
				asset_id         = cmd.asset_id,
				note             = cmd.note,
				username         = cmd.username,
				target_userid    = cmd.target_userid,
				code             = cmd.code,
				action           = cmd.action,
				userids          = cmd.userids,
				forceOverwrite   = cmd.forceOverwrite,
			}, cmd.executor or "Discord Bot")
			if result and result.success then processed = processed + 1 end
		end)
		if not cmdOk then
			safeLog("Command error '" .. tostring(cmd.command) .. "': " .. tostring(cmdErr), "WARN")
		end
	end)

	if processed > 0 then
		safeHttpRequest(API_URL .. "/clear_commands", "POST", { cleared = processed })
	end

	return processed
end

local function updatePlayerCount()
	local _, err = safeHttpRequest(API_URL .. "/update_players", "POST",
		{ count = #Players:GetPlayers() })
	return err == nil
end

-- ============================================================
-- DATASTORE COMMAND QUEUE  (HTTP fallback)
-- ============================================================
local TRANSPORT_HTTP      = "HTTP"
local TRANSPORT_DATASTORE = "DATASTORE"
local _activeTransport    = nil
local DS_QUEUE_KEY        = "pending_commands"

local function fetchCommandsFromDataStore()
	local processed = 0
	pcall(function()
		local commands = nil
		safeDataStoreOperation(CommandQueueStore, "update", DS_QUEUE_KEY, function(current)
			if type(current) ~= "table" or #current == 0 then return current end
			commands = current
			return {}
		end)
		if not commands or #commands == 0 then return end
		tbl.each(commands, function(cmd)
			pcall(function()
				local result = handleAPIRequest("/send_command", {
					command          = tostring(cmd.command  or ""),
					userid           = tonumber(cmd.userid   or 0),
					reason           = tostring(cmd.reason   or "KynxYY"),
					duration         = cmd.duration,
					duration_seconds = cmd.duration_seconds,
					message          = tostring(cmd.message  or ""),
					asset_id         = cmd.asset_id,
					note             = tostring(cmd.note     or ""),
					username         = tostring(cmd.username or ""),
					target_userid    = cmd.target_userid,
					code             = cmd.code,
					userids          = cmd.userids,
					forceOverwrite   = cmd.forceOverwrite,
				}, tostring(cmd.executor or "Discord Bot"))
				if result and result.success then processed = processed + 1 end
			end)
			task.wait(0.05)
		end)
	end)
	return processed
end

local function enqueueCommand(commandObj)
	if not commandObj or not commandObj.command then return false end
	local ok = pcall(function()
		safeDataStoreOperation(CommandQueueStore, "update", DS_QUEUE_KEY, function(current)
			if type(current) ~= "table" then current = {} end
			current[#current + 1] = commandObj
			return current
		end)
	end)
	return ok
end

-- ============================================================
-- HTTP RELAY SYSTEM
-- ============================================================
local RELAY_ADMIN_IDS = {
	1897513544, 2061851678, 3518888067,
	17000297, 90491699, 3673137505, 15106403,
}
local HttpRelayEvent = nil
local _relayActive   = false
local _lastRelayPing = 0

local function isRelayAdmin(userId)
	userId = tonumber(userId) or 0
	if tbl.contains(RELAY_ADMIN_IDS, userId) then return true end
	local p = Players:GetPlayerByUserId(userId)
	if p then
		local ok, isAdmin = pcall(function() return p:GetAttribute("KynxYY_Admin") == true end)
		if ok and isAdmin then return true end
	end
	return false
end

local function setupHttpRelay()
	local ok, err = pcall(function()
		HttpRelayEvent      = ReplicatedStorage:FindFirstChild("KynxYY_HttpRelay")
			or Instance.new("RemoteEvent", ReplicatedStorage)
		HttpRelayEvent.Name = "KynxYY_HttpRelay"
	end)
	if not ok then safeLog("[HttpRelay] Setup failed: " .. tostring(err), "ERROR"); return false end

	HttpRelayEvent.OnServerEvent:Connect(function(player, relayType, payload)
		if not isRelayAdmin(player.UserId) then return end
		_relayActive   = true
		_lastRelayPing = tick()

		if relayType == "commands" then
			local decOk, commands = pcall(function()
				return HttpService:JSONDecode(tostring(payload or "[]"))
			end)
			if not decOk or type(commands) ~= "table" then return end
			local count = 0
			tbl.each(commands, function(cmd)
				pcall(function()
					local result = handleAPIRequest("/send_command", {
						command  = tostring(cmd.command  or ""),
						userid   = tonumber(cmd.userid   or 0),
						reason   = tostring(cmd.reason   or "KynxYY"),
						duration = cmd.duration,
						message  = tostring(cmd.message  or ""),
						asset_id = cmd.asset_id,
						note     = tostring(cmd.note     or ""),
						username = tostring(cmd.username or ""),
						code     = cmd.code,
						userids  = cmd.userids,
						forceOverwrite = cmd.forceOverwrite,
					}, "Relay:" .. player.Name)
					if result and result.success then count = count + 1 end
				end)
			end)
			if count > 0 then
				pcall(function() HttpRelayEvent:FireClient(player, "clear", count) end)
			end
		elseif relayType == "ping" then
			pcall(function()
				HttpRelayEvent:FireClient(player, "pong", {
					httpDisabled = _httpEnabled == false, version = KYNXYY_VERSION,
				})
			end)
		end
	end)

	task.spawn(function()
		while true do
			task.wait(30)
			if _relayActive and (tick() - _lastRelayPing) > 60 then
				_relayActive = false
				safeLog("[HttpRelay] Relay timed out", "WARN")
			end
		end
	end)

	safeLog("[HttpRelay] Ready", "INFO")
	return true
end

local function requestRelayFromAdmins()
	if not HttpRelayEvent then return end
	tbl.each(RELAY_ADMIN_IDS, function(adminId)
		local p = Players:GetPlayerByUserId(adminId)
		if p then
			pcall(function()
				HttpRelayEvent:FireClient(p, "activate", { apiUrl = API_URL, version = KYNXYY_VERSION })
			end)
		end
	end)
end

-- ============================================================
-- FETCH COMMANDS  (transport selection)
-- ============================================================
local function fetchCommands()
	if _httpEnabled == true then
		if _activeTransport ~= TRANSPORT_HTTP then
			_activeTransport = TRANSPORT_HTTP
			safeLog("[Transport] HTTP polling (primary)", "INFO")
		end
		return fetchCommandsHTTP()
	end

	if _httpEnabled == false then
		if _relayActive and (tick() - _lastRelayPing) < 60 then
			if _activeTransport ~= "RELAY" then
				_activeTransport = "RELAY"
				safeLog("[Transport] LocalScript HTTP relay", "INFO")
			end
			return fetchCommandsFromDataStore()
		end
		if _activeTransport ~= TRANSPORT_DATASTORE then
			_activeTransport = TRANSPORT_DATASTORE
			safeLog("[Transport] DataStore command queue (fallback)", "WARN")
		end
		return fetchCommandsFromDataStore()
	end

	-- nil = first call, probe HTTP
	local result = fetchCommandsHTTP()
	if _httpEnabled == true then
		_activeTransport = TRANSPORT_HTTP
	elseif _httpEnabled == false then
		_activeTransport = TRANSPORT_DATASTORE
		safeLog("[Transport] HTTP disabled — switched to DataStore fallback", "WARN")
	end
	return result
end

local function runHttpStatusCheck()
	task.spawn(function()
		task.wait(3)
		if _httpEnabled == false then
			warn([[
[KynxYY] HTTP is DISABLED.
Enable: create.roblox.com → Your game → Settings → Security → Allow HTTP Requests → Save
While disabled, commands use DataStore queue.]])
			sendAlert("WARN", "HTTP Disabled",
				"Enable HTTP in Creator Dashboard → Security → Allow HTTP Requests.")
			task.wait(2)
			requestRelayFromAdmins()
		end
		while true do
			task.wait(30)
			if _httpEnabled == false then
				local okHttp, _ = pcall(function() HttpService:GetAsync(API_URL .. "ping", true) end)
				if okHttp then
					_httpEnabled     = true
					_activeTransport = TRANSPORT_HTTP
					safeLog("[Transport] HTTP restored — switched back to HTTP", "INFO")
					sendAlert("INFO", "HTTP Restored", "KynxYY switched back to HTTP transport.")
				end
			end
		end
	end)
end

-- ============================================================
-- CROSS-SERVER SYNC  SUBSCRIBERS
-- ============================================================
local function setupCrossServerSync()
	if not isMessagingAvailable() then
		safeLog("[CrossServer] MessagingService unavailable", "WARN")
		return false
	end
	local subscribed = 0

	local function sub(topic, fn)
		local ok2, err = pcall(function() MessagingService:SubscribeAsync(topic, fn) end)
		if ok2 then subscribed = subscribed + 1
		else safeLog("[CrossServer] Subscribe failed (" .. topic .. "): " .. tostring(err), "WARN") end
	end

	sub(SYNC_TOPIC_BAN, function(msg)
		local ok2, payload = pcall(function() return HttpService:JSONDecode(msg.Data) end)
		if not ok2 or not payload then return end
		local uid = tonumber(payload.userId) or 0
		if uid == 0 then return end
		local player = Players:GetPlayerByUserId(uid)
		if player and not isWhitelisted(uid) then
			safeKickPlayer(player,
				"[ KynxYY ]\nYou have been banned.\nReason: " .. tostring(payload.reason or "KynxYY"))
		end
	end)

	sub(SYNC_TOPIC_UNBAN, function(msg)
		local ok2, payload = pcall(function() return HttpService:JSONDecode(msg.Data) end)
		if ok2 and payload then
			safeLog("[CrossServer] Unban sync for UserId: " .. tostring(payload.userId), "INFO")
		end
	end)

	sub(SYNC_TOPIC_KICK, function(msg)
		local ok2, payload = pcall(function() return HttpService:JSONDecode(msg.Data) end)
		if not ok2 or not payload then return end
		local uid = tonumber(payload.userId) or 0
		if uid == 0 then return end
		local player = Players:GetPlayerByUserId(uid)
		if player and not isWhitelisted(uid) then
			safeKickPlayer(player,
				"[ KynxYY ]\nYou have been kicked.\nReason: " .. tostring(payload.reason or "KynxYY"))
		end
	end)

	if subscribed > 0 then
		safeLog("[CrossServer] " .. subscribed .. "/3 topics active", "INFO")
		return true
	end
	return false
end

-- ============================================================
-- PLAYER ADDED / REMOVING
-- ============================================================
local function connectPlayerAdded()
	Players.PlayerAdded:Connect(function(player)
		if not player or not player:IsA("Player") then return end
		local userId = player.UserId

		if isWhitelisted(userId) then
			safeLog("[Whitelist] " .. player.Name .. " (UserId:" .. userId .. ") — all checks bypassed", "INFO")
			return
		end

		safeLog("Player joining: " .. player.Name .. " (UserId:" .. userId .. ")")

		local isPCBan, pcBanData = checkPCBan(userId)
		if isPCBan then
			safeKickPlayer(player, "[ KynxYY ]\nYour device is permanently banned.\nReason: "
				.. (pcBanData and pcBanData.reason or "KynxYY"))
			return
		end

		local isTempBanned, tempBanData = checkTempBan(userId)
		if isTempBanned then
			local remaining = math.max(0, math.ceil(((tempBanData.expiresAt or 0) - os.time()) / 60))
			safeKickPlayer(player, "[ KynxYY ]\nYou are temporarily banned for "
				.. remaining .. " minute(s).\nReason: " .. (tempBanData.reason or "KynxYY"))
			return
		end

		local banData = safeDataStoreOperation(BanStore, "get", tostring(userId))
		if banData then
			local banTime  = banData.timestamp or 0
			local dur      = banData.duration  or -1
			local reason   = banData.reason    or "KynxYY"
			local now      = os.time()

			if dur == -1 then
				safeKickPlayer(player, "[ KynxYY ]\nYou are permanently banned.\nReason: " .. reason)
			elseif dur == 0 then
				safeDataStoreOperation(BanStore, "remove", tostring(userId))
				removeFromAllBansList(userId)
			elseif now < banTime + (dur * 86400) then
				local remaining = math.ceil((banTime + (dur * 86400) - now) / 86400)
				safeKickPlayer(player, "[ KynxYY ]\nYou are banned.\nReason: " .. reason
					.. "\nExpires in: " .. remaining .. " day(s).")
			else
				safeDataStoreOperation(BanStore, "remove", tostring(userId))
				removeFromAllBansList(userId)
				safeLog("Ban expired: " .. player.Name)
			end
		end
	end)

	Players.PlayerRemoving:Connect(function(player)
		if not player or not player:IsA("Player") then return end
	end)
end

-- ============================================================
-- MAIN LOOP
-- ============================================================
local function mainLoop()
	local iteration        = 0
	local lastCmdCheck     = 0
	local lastPlayerUpdate = 0
	local lastCleanup      = 0

	safeLog("Main loop started (KynxYY v" .. KYNXYY_VERSION .. ")", "INFO")

	while true do
		iteration = iteration + 1
		local now = tick()

		if now - lastCmdCheck > 3 then
			local ok2, err = pcall(fetchCommands)
			if not ok2 then safeLog("fetchCommands error: " .. tostring(err), "ERROR") end
			lastCmdCheck = now
		end

		if now - lastPlayerUpdate > 5 then
			pcall(updatePlayerCount)
			lastPlayerUpdate = now
		end

		if now - lastCleanup > 60 then
			local expired = {}
			tbl.eachDict(COMMAND_COOLDOWNS, function(cmds, exec)
				local hasActive = false
				tbl.eachDict(cmds, function(lastUsed, _)
					if now - lastUsed < 30 then hasActive = true end
				end)
				if not hasActive then expired[#expired + 1] = exec end
			end)
			tbl.each(expired, function(exec) COMMAND_COOLDOWNS[exec] = nil end)

			local stale = {}
			tbl.eachDict(SyncLastSent, function(t, uid)
				if now - t > 60 then stale[#stale + 1] = uid end
			end)
			tbl.each(stale, function(uid) SyncLastSent[uid] = nil end)
			lastCleanup = now
		end

		if iteration % 20 == 0 then
			safeLog(string.format(
				"[v%s] Players:%d | Blacklist:%d | Whitelist:%d | Loop:%d",
				KYNXYY_VERSION, #Players:GetPlayers(),
				#getAllBlacklistedAssets(), tbl.count(BanWhitelistCache), iteration
			))
		end

		task.wait(1)
	end
end

-- ============================================================
-- INITIALIZATION  (order matters — DataStores first)
-- ============================================================
initializeDataStores()
initializeEvents()       -- PersonalMessageEvent assigned here
loadAssetBlacklist()
loadBanWhitelist()
setupAssetMonitoring()
setupAlertSystem()
runAutoUnban()
cleanupFalsePositiveBans()
setupCrossServerSync()
setupHttpRelay()
runHttpStatusCheck()
connectPlayerAdded()

safeLog("=== KynxYY v" .. KYNXYY_VERSION .. " Initialized ===", "INFO")

local loopOk, loopErr = pcall(mainLoop)
if not loopOk then
	safeLog("CRITICAL: Main loop crashed: " .. tostring(loopErr), "ERROR")
	task.spawn(function()
		while true do
			task.wait(1)
			local ok2, err = pcall(mainLoop)
			if not ok2 then safeLog("Loop restart failed: " .. tostring(err), "ERROR") end
		end
	end)
end

-- ============================================================
-- PUBLIC API
-- ============================================================
return {
	version                   = KYNXYY_VERSION,
	tbl                       = tbl,

	BanAsync                  = BanAsync,
	BanAsyncAll               = BanAsyncAll,
	NormalBanAsync            = NormalBanAsync,
	TempBanAsync              = TempBanAsync,
	checkTempBan              = checkTempBan,
	getBanHistory             = getBanHistory,
	getAllBans                 = getAllBans,
	checkPCBan                = checkPCBan,
	exportBansJSON            = exportBansJSON,
	banAllLinkedAccounts      = banAllLinkedAccounts,

	unBanAsync                = unBanAsync,
	NormalUnbanAsync          = NormalUnbanAsync,
	UnbanAsync                = UnbanAsync,
	UnbanAsyncList            = UnbanAsyncList,

	isWhitelisted             = isWhitelisted,
	addToWhitelist            = addToWhitelist,
	removeFromWhitelist       = removeFromWhitelist,
	getWhitelistAll           = getWhitelistAll,

	isAssetBlacklisted        = isAssetBlacklisted,
	addAssetToBlacklist       = addAssetToBlacklist,
	removeAssetFromBlacklist  = removeAssetFromBlacklist,
	getAllBlacklistedAssets    = getAllBlacklistedAssets,
	getBlacklistedAssetsWithInfo = getBlacklistedAssetsWithInfo,
	clearAllBlacklistedAssets = clearAllBlacklistedAssets,
	validateAssetId           = validateAssetId,
	normalizeAssetId          = normalizeAssetId,
	extractPossibleAssetIds   = extractPossibleAssetIds,

	addPlayerNote             = addPlayerNote,
	getPlayerNotes            = getPlayerNotes,
	clearPlayerNotes          = clearPlayerNotes,

	getUserLogs               = getUserLogs,
	getServerLogs             = getServerLogs,
	logUserAction             = logUserAction,

	safeLog                   = safeLog,
	safeKickPlayer            = safeKickPlayer,
	handleAPIRequest          = handleAPIRequest,

	linkAccounts              = linkAccounts,
	getLinkedAccounts         = getLinkedAccounts,
	broadcastToPlayer         = broadcastToPlayer,

	alertBanExecuted          = alertBanExecuted,
	alertCustom               = alertCustom,
	addAlertAdmin             = addAlertAdmin,
	removeAlertAdmin          = removeAlertAdmin,
	getAlertAdmins            = getAlertAdmins,
	setRuntimeAdmin           = setRuntimeAdmin,

	setupHttpRelay             = setupHttpRelay,
	fetchCommandsFromDataStore = fetchCommandsFromDataStore,
	enqueueCommand             = enqueueCommand,

	setupCrossServerSync       = setupCrossServerSync,
	broadcastBanToServers      = broadcastBanToServers,
	broadcastUnbanToServers    = broadcastUnbanToServers,
	broadcastKickToServers     = broadcastKickToServers,
	crossServerKick            = crossServerKick,

	getPlayerInfo             = getPlayerInfo,
	checkCommandCooldown      = checkCommandCooldown,
	OfficialBanAsync          = OfficialBanAsync,
	OfficialUnbanAsync        = OfficialUnbanAsync,
	isOfficialBanAPIAvailable = isOfficialBanAPIAvailable,
}
