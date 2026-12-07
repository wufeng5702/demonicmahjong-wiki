#!/usr/bin/env python3
"""规则/数值配置表提取 (P0/P1)。

数据源均为本体 sharedassets (类型树被剥离, 需按 dump.cs 字段顺序手工解析):
  - TalentPayload / TalentPayloadList         天赋, 含 400-403 封禁额度
  - GameConfig                                全局数值
  - DifficultyPayload / DifficultyPayloadList 难度档位
  - BattleRewardsList (SerializeReference)    关卡奖励与稀有度权重
  - MapNodeRandomPool / MapRandomPoolItem     地图节点刷新权重
  - CharacterRecommendBanLingYong*            角色推荐封禁灵俑
  - 各类黑名单/待解锁池                        不能直接获得 / 需解锁的条目
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import UnityPy
from UnityPy.enums import ClassIDType

from config import GAME_DATA_DIR, locate_shared_data_files
from logwarn import flush_warns, warn
from rawparse import ParseError, RawReader, parse_payload, read_ls

TARGETS = {
    "TalentPayload", "TalentPayloadList", "TalentPayloadListFreeEdition",
    "GameConfig", "DifficultyPayload", "DifficultyPayloadList",
    "BattleRewardsList", "MapNodeRandomPool", "MapRandomPoolItem",
    "CharacterRecommendBanLingYongItem", "CharacterRecommendBanLingYongList",
    "OfferingLockedList", "RelicBlackList", "RelicNeedUnLockedList",
    "XiaoChouPaiBeginnerList", "XiaoChouPaiBlackList", "XiaoChouPaiNeedUnLockedList",
    "XiaoChouPaiPayload",  # 难度档位引用的封禁灵俑
    "RarityWeightSo",      # 稀有度基础权重 (battleRewards.*Weight 的加数基准)
}

RARITY_WEIGHT_KEYS = {
    "LingYongBasicsRarityWeight": "lingYong",
    "YiWuBasicsRarityWeight": "relic",
    "JiPinBasicsRarityWeight": "offering",
}

POOL_KEYS = {
    "OfferingLockedList": "offeringLocked",
    "RelicBlackList": "relicBlack",
    "RelicNeedUnLockedList": "relicNeedUnlock",
    "XiaoChouPaiBeginnerList": "lingyongBeginner",
    "XiaoChouPaiBlackList": "lingyongBlack",
    "XiaoChouPaiNeedUnLockedList": "lingyongNeedUnlock",
}

BAN_TALENTS = {400: "普通", 401: "稀有", 402: "史诗", 403: "传说"}

GAME_CONFIG_FIELDS = (
    "hp", "hpMax", "soul", "soulMax", "soulRestore", "soulRestoreParam",
    "shopRefreshPrice", "shopRefreshIncrementalPrice", "swapPaiRoundTotal",
    "swapPaiTurnTotal", "initSwapPaiTotal", "huPaiSlotsCount",
    "sellMultiplier", "buyBackMultiplier", "baseScore", "coin",
    "outGameCoinsMulti", "inGameCoinsMulti", "paiMianBaseScore",
    "lingYongSlotNum", "lingYongNumLimit", "lingYongRepositorySlotNum",
    "lingYongRepositoryNumLimit", "offeringSlotNum", "offeringNumLimit",
    "swapLimit", "skillGetRelicCount", "skillGetLingYongCount",
    "huPaiSlotsCountSoftLimit", "huPaiSlotsCountHardLimit",
    "discardContainerLength", "mobileDiscardContainerLength",
    "discardSwapLength", "mobileDiscardSwapLength",
)


def _header(r):
    r.pptr()
    r.b1()
    r.pptr()
    return r.string()


def _i32_array(r):
    r._align()
    n = r.i32()
    if not 0 <= n <= 100_000:
        raise ParseError(f"bad int[] len {n} @{r.p}")
    return [r.i32() for _ in range(n)]


def _pptr_array(r):
    r._align()
    n = r.i32()
    if not 0 <= n <= 100_000:
        raise ParseError(f"bad PPtr[] len {n} @{r.p}")
    return [r.pptr()["path_id"] for _ in range(n)]


def _check_end(r, raw, label):
    """字段布局校验: 有剩余字节说明 dump.cs 与游戏版本不一致。"""
    if r.p != len(raw):
        raise ParseError(f"{label}: 解析到 {r.p}/{len(raw)} 字节, 字段布局可能已变")


def _num(s):
    try:
        n = int(s)
        return n
    except (TypeError, ValueError):
        return s


def _parse_id_list(raw):
    r = RawReader(raw)
    name = _header(r)
    out = {"name": name, "ids": _i32_array(r)}
    _check_end(r, raw, name)
    return out


def _parse_talent_level(r):
    return {
        "param": _num(r.string()),
        "paramKey": read_ls(r),
        "price": r.f32(),
        "descKey": read_ls(r),
        "upgradeDescKey": read_ls(r),
        "unlockParam": _num(r.string()),
        "unlockDescKey": read_ls(r),
    }


def _parse_talent(raw):
    r = RawReader(raw)
    _header(r)
    out = {
        "id": r.i32(),
        "index": r.i32(),
        "displayName": r.string(),
        "nameKey": read_ls(r),
        "description": r.string(),
        "icon": r.pptr(),
        "lockedInFreeEdition": r.b1(),
        "xiaoChouPaiPayload": r.pptr(),
    }
    r._align()
    n = r.i32()
    if not 0 <= n <= 1000:
        raise ParseError(f"TalentPayload: bad paramArray len {n}")
    out["levels"] = [_parse_talent_level(r) for _ in range(n)]
    _check_end(r, raw, f"TalentPayload/{out['id']}")
    return out


def _parse_ref_list(raw, label):
    r = RawReader(raw)
    _header(r)
    refs = _pptr_array(r)
    _check_end(r, raw, label)
    return refs


def _parse_game_config(raw):
    r = RawReader(raw)
    _header(r)
    vals = {}
    for name in GAME_CONFIG_FIELDS[:12]:
        vals[name] = r.i32()
    for name in GAME_CONFIG_FIELDS[12:15]:
        vals[name] = round(r.f32(), 4)
    vals["coin"] = r.i32()
    for name in GAME_CONFIG_FIELDS[16:18]:
        vals[name] = round(r.f32(), 4)
    for name in GAME_CONFIG_FIELDS[18:]:
        vals[name] = r.i32()
    vals["paiMianSize"] = [round(r.f32(), 4) for _ in range(3)]
    vals["dragDeltaDistance"] = round(r.f32(), 4)
    vals["lingYongUnlockLevelPrice"] = _i32_array(r)
    _check_end(r, raw, "GameConfig")
    return vals


def _parse_difficulty(raw):
    r = RawReader(raw)
    _header(r)
    out = {
        "id": r.i32(),
        "icon": r.pptr(),
        "rewardDescription": r.string(),
        "rewardParam": round(r.f32(), 4),
        "punishmentDescription": r.string(),
        "bannedRefs": _pptr_array(r),
        "rewardKey": read_ls(r),
        "punishmentKey": read_ls(r),
    }
    _check_end(r, raw, f"DifficultyPayload/{out['id']}")
    return out


def _parse_battle_rewards(raw):
    """SerializeReference: count × i64 引用 → 类型块 → 内联对象字段。"""
    r = RawReader(raw)
    _header(r)
    r._align()
    n = r.i32()
    r.p += n * 8  # managed reference ids
    r.i32()       # managed 数据块标记 (实测 2)
    count = r.i32()
    out = []
    for _ in range(count):
        r.i64()
        type_name = r.string()
        r.string()  # namespace
        r.string()  # assembly
        if type_name != "BattleRewards":
            raise ParseError(f"BattleRewardsList: 未知内联类型 {type_name}")
        e = {"levelId": r.i32(), "coins": r.i32(), "lingYongProbability": round(r.f32(), 4)}
        e["lingYongWeight"] = _i32_array(r)
        e["relicProbability"] = round(r.f32(), 4)
        e["relicWeight"] = _i32_array(r)
        e["offeringProbability"] = round(r.f32(), 4)
        e["offeringWeight"] = _i32_array(r)
        out.append(e)
    _check_end(r, raw, "BattleRewardsList")
    return out


def _parse_rarity_weight(raw):
    r = RawReader(raw)
    name = _header(r)
    out = {
        "name": name,
        "displayName": r.string(),
        "weights": _i32_array(r),
    }
    _check_end(r, raw, name)
    out["rarityIds"] = list(range(1, len(out["weights"]) + 1))
    return out


def _parse_map_pool(raw):
    r = RawReader(raw)
    _header(r)
    out = {"mapPoolType": r.i32(), "itemRefs": _pptr_array(r)}
    _check_end(r, raw, "MapNodeRandomPool")
    return out


def _parse_map_item(raw):
    r = RawReader(raw)
    _header(r)
    out = {
        "id": r.string(),
        "itemName": r.string(),
        "nameKey": read_ls(r),
        "desc": r.string(),
        "descKey": read_ls(r),
    }
    out["iconRefs"] = _pptr_array(r)
    out["weight"] = r.i32()
    out["enabled"] = r.b1()
    out["dlcId"] = r.string()
    out["checkEnable"] = r.string()
    out["eventRef"] = r.pptr()["path_id"]
    _check_end(r, raw, f"MapRandomPoolItem/{out['id']}")
    return out


def _parse_recommend_item(raw):
    r = RawReader(raw)
    _header(r)
    out = {"characterId": r.i32(), "lingyongIds": _i32_array(r)}
    _check_end(r, raw, f"CharacterRecommendBanLingYongItem/{out['characterId']}")
    return out


def _collect(paths):
    by_class = defaultdict(list)
    raws = {}
    candidates = [paths["base"], paths["characters"]]
    if not all(Path(p).exists() for p in candidates):
        candidates = sorted(GAME_DATA_DIR.glob("*.assets"))
    for path in candidates:
        env = UnityPy.load(str(path))
        for obj in env.objects:
            if obj.type != ClassIDType.MonoBehaviour:
                continue
            try:
                sn = obj.read(check_read=False).m_Script.read().m_ClassName
            except Exception:
                continue
            if sn not in TARGETS:
                continue
            raw = obj.get_raw_data()
            by_class[sn].append((obj.path_id, raw))
            raws[obj.path_id] = raw
    return by_class, raws


def _parse_one(by_class, cls, fn):
    out = []
    for _pid, raw in by_class.get(cls, []):
        try:
            out.append(fn(raw))
        except Exception as e:
            warn(f"{cls}: {e}")
    return out


def extract_config_data(i2, paths=None):
    """返回可直接写入 data.json 的规则/数值配置 section。"""
    paths = paths or locate_shared_data_files()
    by_class, raws = _collect(paths)
    result = {}

    # 天赋: 正式版列表与免费版列表各有 24 项同 ID 对象, 只取正式版
    full_refs = set()
    for refs in _parse_one(by_class, "TalentPayloadList",
                           lambda raw: _parse_ref_list(raw, "TalentPayloadList")):
        full_refs.update(refs)
    free_refs = set()
    for refs in _parse_one(by_class, "TalentPayloadListFreeEdition",
                           lambda raw: _parse_ref_list(raw, "TalentPayloadListFreeEdition")):
        free_refs.update(refs)
    selected = []
    for pid, raw in by_class.get("TalentPayload", []):
        if pid not in full_refs or pid in free_refs:
            continue
        try:
            e = _parse_talent(raw)
        except Exception as exc:
            warn(f"TalentPayload: {exc}")
            continue
        levels = []
        for i, lv in enumerate(e.pop("levels")):
            levels.append({
                "level": i,
                "param": lv["param"],
                "price": int(lv["price"]) if lv["price"].is_integer() else round(lv["price"], 4),
                "paramKey": lv["paramKey"],
                "descKey": lv["descKey"],
                "desc": tr_text(lv["descKey"], i2),
                "upgradeDescKey": lv["upgradeDescKey"],
                "upgradeDesc": tr_text(lv["upgradeDescKey"], i2),
                "unlockParam": lv["unlockParam"],
                "unlockDescKey": lv["unlockDescKey"],
                "unlockDesc": tr_text(lv["unlockDescKey"], i2),
            })
        e["levels"] = levels
        e["name"] = tr_text(e["nameKey"], i2) or e["displayName"]
        e.pop("displayName", None)
        e.pop("icon", None)
        selected.append(e)
    selected.sort(key=lambda e: e["id"])
    result["talents"] = selected

    # 封禁额度速查 (talents 400-403 的派生视图, 不引入第二份源数据)
    ban_quota = {}
    for e in selected:
        if e["id"] in BAN_TALENTS:
            ban_quota[BAN_TALENTS[e["id"]]] = {
                "talentId": e["id"],
                "name": e["name"],
                "unlockParam": e["levels"][0]["unlockParam"] if e["levels"] else None,
                "quotaByLevel": [lv["param"] for lv in e["levels"]],
            }
    result["banQuota"] = ban_quota

    # 稀有度基础权重: battleRewards.*Weight 是在这些权重上做加减
    rarity_weights = {}
    for e in _parse_one(by_class, "RarityWeightSo", _parse_rarity_weight):
        rarity_weights[RARITY_WEIGHT_KEYS.get(e["name"], e["name"])] = e
    result["rarityWeights"] = rarity_weights

    # 全局配置 / 难度 / 关卡奖励 / 地图池 / 推荐封禁 / 黑名单
    game = _parse_one(by_class, "GameConfig", _parse_game_config)
    if game:
        result["gameConfig"] = game[0]

    xiao_ids = {}
    for pid, raw in by_class.get("XiaoChouPaiPayload", []):
        try:
            xiao_ids[pid] = parse_payload(raw, "XiaoChouPaiPayload").get("id")
        except Exception as e:
            warn(f"XiaoChouPaiPayload: {e}")

    diffs = _parse_one(by_class, "DifficultyPayload", _parse_difficulty)
    for d in diffs:
        d["bannedLingyongIds"] = [xiao_ids[r] for r in d.pop("bannedRefs")
                                  if xiao_ids.get(r) is not None]
        d["reward"] = tr_text(d["rewardKey"], i2) or d.pop("rewardDescription")
        d["punishment"] = tr_text(d["punishmentKey"], i2) or d.pop("punishmentDescription")
    result["difficulties"] = sorted(diffs, key=lambda e: e["id"])

    result["battleRewards"] = sorted(
        (e for rows in _parse_one(by_class, "BattleRewardsList", _parse_battle_rewards)
         for e in rows), key=lambda e: e["levelId"])

    items = {}
    for pid, raw in by_class.get("MapRandomPoolItem", []):
        try:
            e = _parse_map_item(raw)
            e["name"] = tr_text(e["nameKey"], i2) or e["itemName"]
            e.pop("itemName", None)
            e.pop("desc", None)
            items[pid] = e
        except Exception as e:
            warn(f"MapRandomPoolItem: {e}")
    pools = []
    for raw_pool in _parse_one(by_class, "MapNodeRandomPool", _parse_map_pool):
        entries = [items[pid] for pid in raw_pool["itemRefs"] if pid in items]
        entries.sort(key=lambda e: (e["id"], e["name"]))
        pools.append({"mapPoolType": raw_pool["mapPoolType"], "items": entries})
    pools.sort(key=lambda p: p["mapPoolType"])
    result["mapPools"] = pools

    recs = _parse_one(by_class, "CharacterRecommendBanLingYongItem", _parse_recommend_item)
    recs.sort(key=lambda e: e["characterId"])
    result["recommendedBans"] = recs

    pools_cfg = {}
    for cls, key in POOL_KEYS.items():
        parsed = _parse_one(by_class, cls, _parse_id_list)
        if parsed:
            pools_cfg[key] = parsed[0]["ids"]
    result["itemPools"] = pools_cfg

    flush_warns("extract_config")
    return result


def tr_text(key, i2):
    from i2parse import tr
    return tr(key, i2) if key else ""
