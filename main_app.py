from flask import Flask, render_template, request, jsonify, redirect
import random
from datetime import datetime
import threading
import os
import requests
import json

app = Flask(__name__)

game_rooms = {}
next_player_id = 1
timers = {}

# AI发言API配置
AI_API_KEY = os.environ.get('AI_API_KEY', "9849c7a9bce64800ad4a2cf11ada8cdf.JeO0qJ7G06mZEZYg")

ROLE_CONFIG = {
    6: ["werewolf","werewolf","seer","witch","villager","villager"],
    7: ["werewolf","werewolf","seer","witch","villager","villager","villager"],
    8: ["werewolf","werewolf","seer","witch","hunter","villager","villager","villager"],
    9: ["werewolf","werewolf","werewolf","seer","witch","hunter","villager","villager","villager"],
    10: ["werewolf","werewolf","werewolf","seer","witch","hunter","villager","villager","villager","villager"],
    11: ["werewolf","werewolf","werewolf","seer","witch","hunter","guard","villager","villager","villager","villager"],
    12: ["werewolf","werewolf","werewolf","seer","witch","hunter","guard","villager","villager","villager","villager","villager"],
}

ROLE_NAMES = {
    "werewolf": "狼人", "seer": "预言家", "witch": "女巫",
    "hunter": "猎人", "villager": "平民", "guard": "守卫"
}

def make_room(total, ai_mode="simple"):
    code = str(random.randint(10000000, 99999999))
    return {
        "code": code, "total": total, "real": 1,
        "players": [], "state": "waiting", "phase": "",
        "round": 0, "alive": [], "wolf_team": [],
        "wolf_target": None, "wolf_submitted": [],
        "wolf_votes": {},
        "wolf_discuss_messages": [],
        "wolf_discuss_finished": [],
        "wolf_tie_notice": False,
        "antidote_used": False, "poison_used": False,
        "poison_target": None, "protected": None,
        "guard_target": None,
        "guard_last_target": None,
        "guard_submitted": [],
        "witch_anti_submitted": [], "witch_poison_submitted": [],
        "seer_submitted": [],
        "votes": {}, "speak_list": [],
        "speak_now": 0, "speak_log": {}, "seer_log": {},
        "last_words": {},
        "hunter_shot": None,
        "hunter_waiting": False,
        "log": [], "host": 1,
        "time_start": None, "time_len": 0,
        "waiting_for_last_words": False,
        "players_need_last_words": [],
        "last_words_timeout": None,
        "ai_mode": ai_mode,
        "players_left_game": [],
        "game_end_time": None,
        "marked_for_deletion": False,
    }

def make_player(pid, name, ai=False):
    return {
        "id": pid, "name": name, "role": "",
        "alive": True, "ai": ai, "antidote": False,
        "poison": False, "watch": False, "voted": False,
        "has_spoken_last_words": False,
    }

def get_ai_smart_speak(room, ai_player, round_num):
    """生成智能发言 - 公共发言阶段"""
    ai_mode = room.get("ai_mode", "simple")
    if ai_mode != "smart":
        return None
    
    alive_players = [p for p in room["players"] if p["alive"]]
    alive_count = len(alive_players)
    wolf_count = len([p for p in alive_players if p["role"] == "werewolf"])
    good_count = alive_count - wolf_count
    
    recent_logs = room["log"][-3:] if len(room["log"]) >= 3 else room["log"]
    recent_events = '，'.join([log for log in recent_logs if '出局' in log or '平安夜' in log or '放逐' in log]) if recent_logs else '暂无'
    
    current_round_speak = room["speak_log"].get(str(round_num), {})
    previous_speaks = []
    for sid, content in list(current_round_speak.items())[-3:]:
        for p in room["players"]:
            if str(p["id"]) == sid:
                previous_speaks.append(f"{p['name']}说：{content}")
                break
    
    role_name = ROLE_NAMES.get(ai_player['role'], ai_player['role'])
    
    prompt = f"""你是一个正在玩狼人杀的玩家，请用一句话发言（20字以内）。

基本信息：
- 你的号码：{ai_player['id']}号
- 你的名字：{ai_player['name']}
- 你的身份：{role_name}
- 当前轮次：第{round_num}轮
- 存活人数：{alive_count}人（{good_count}好 vs {wolf_count}狼）
- 最近情况：{recent_events}
- 前面的人说：{'；'.join(previous_speaks) if previous_speaks else '还没有人发言'}

要求：
1. 说话要像真人玩家，简单直接
2. 不要暴露你的真实身份
3. 20字以内

直接输出发言内容："""

    try:
        headers = {
            "Authorization": f"Bearer {AI_API_KEY}",
            "Content-Type": "application/json"
        }
        data = {
            "model": "glm-4-flash",
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "max_tokens": 60,
            "temperature": 0.8
        }
        response = requests.post(
            "https://open.bigmodel.cn/api/paas/v4/chat/completions",
            headers=headers,
            json=data,
            timeout=5
        )
        if response.status_code == 200:
            result = response.json()
            speak = result["choices"][0]["message"]["content"].strip()
            speak = speak.replace('"', '').replace("'", '')
            if len(speak) > 50:
                speak = speak[:50]
            if speak:
                return speak
    except Exception as e:
        print(f"发言生成失败: {e}")
    
    return None

def get_ai_wolf_target(room, ai_player):
    """AI狼人通过API选择袭击目标"""
    ai_mode = room.get("ai_mode", "simple")
    
    candidates = []
    for p in room["players"]:
        if p["alive"] and p["id"] != ai_player["id"] and p["role"] != "werewolf":
            role_hint = ""
            for seer_id, seer_data in room["seer_log"].items():
                if str(p["id"]) in seer_data:
                    role_hint = seer_data[str(p["id"])]
                    break
            candidates.append({
                "id": p["id"],
                "name": p["name"],
                "role_hint": role_hint
            })
    
    if not candidates:
        return None
    
    if ai_mode == "smart":
        player_list = "\n".join([f"- {c['id']}号 {c['name']}" + (f"（可能是{c['role_hint']}）" if c['role_hint'] else "") for c in candidates])
        
        prompt = f"""你是狼人，请选择今晚袭击的目标。

存活的好人玩家：
{player_list}

选择原则：
1. 优先选择可能是预言家或女巫的玩家
2. 如果没有明显目标，随机选一个
3. 不要选狼人队友

只输出数字，不要其他文字："""

        try:
            headers = {
                "Authorization": f"Bearer {AI_API_KEY}",
                "Content-Type": "application/json"
            }
            data = {
                "model": "glm-4-flash",
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "max_tokens": 10,
                "temperature": 0.5
            }
            response = requests.post(
                "https://open.bigmodel.cn/api/paas/v4/chat/completions",
                headers=headers,
                json=data,
                timeout=5
            )
            if response.status_code == 200:
                result = response.json()
                target_text = result["choices"][0]["message"]["content"].strip()
                try:
                    target_id = int(target_text)
                    for c in candidates:
                        if c["id"] == target_id:
                            return target_id
                except:
                    pass
        except Exception as e:
            print(f"AI狼人投票失败: {e}")
    
    return random.choice([c["id"] for c in candidates])

def get_ai_wolf_discuss_speak(room, ai_player, round_num):
    """AI狼人在讨论室发言（仅纯AI局使用）"""
    ai_mode = room.get("ai_mode", "simple")
    if ai_mode != "smart":
        return None
    
    wolf_votes = room.get("wolf_votes", {})
    current_votes = {}
    for voter, target in wolf_votes.items():
        target_name = ""
        for p in room["players"]:
            if p["id"] == target:
                target_name = p["name"]
                break
        if target_name:
            current_votes[target] = current_votes.get(target, 0) + 1
    
    alive_players = [p for p in room["players"] if p["alive"]]
    alive_count = len(alive_players)
    
    prompt = f"""你是狼人杀游戏中的狼人，现在在狼人讨论室和队友讨论今晚袭击谁。

你的信息：
- 你的号码：{ai_player['id']}号
- 你的名字：{ai_player['name']}
- 当前存活人数：{alive_count}人
- 当前投票情况：{current_votes if current_votes else '还没有人投票'}

存活玩家：{', '.join([f'{p["id"]}号{p["name"]}' for p in alive_players if p["id"] != ai_player['id']])}

请用一句话（15字以内）发表意见，比如：
- "我觉得X号有问题"
- "我跟票"
- "先投X号吧"

直接输出发言内容："""

    try:
        headers = {
            "Authorization": f"Bearer {AI_API_KEY}",
            "Content-Type": "application/json"
        }
        data = {
            "model": "glm-4-flash",
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "max_tokens": 60,
            "temperature": 0.8
        }
        response = requests.post(
            "https://open.bigmodel.cn/api/paas/v4/chat/completions",
            headers=headers,
            json=data,
            timeout=5
        )
        if response.status_code == 200:
            result = response.json()
            speak = result["choices"][0]["message"]["content"].strip()
            speak = speak.replace('"', '').replace("'", '')
            if len(speak) > 50:
                speak = speak[:50]
            if speak:
                return speak
    except Exception as e:
        print(f"AI狼人发言失败: {e}")
    
    return None

def replace_player_with_ai(room, player_id):
    player = None
    for p in room["players"]:
        if p["id"] == player_id:
            player = p
            break
    
    if not player or player["ai"]:
        return False
    
    old_name = player["name"]
    old_role = player["role"]
    old_alive = player["alive"]
    old_antidote = player["antidote"]
    old_poison = player["poison"]
    old_watch = player["watch"]
    old_voted = player["voted"]
    old_has_spoken_last_words = player["has_spoken_last_words"]
    
    was_in_wolf_submitted = player_id in room["wolf_submitted"]
    was_in_guard_submitted = player_id in room.get("guard_submitted", [])
    was_in_seer_submitted = player_id in room["seer_submitted"]
    was_in_witch_anti = player_id in room["witch_anti_submitted"]
    was_in_witch_poison = player_id in room["witch_poison_submitted"]
    was_in_wolf_votes = player_id in room["wolf_votes"]
    was_in_wolf_finished = player_id in room["wolf_discuss_finished"]
    was_voted = str(player_id) in room["votes"]
    
    ai_player = make_player(player_id, "AI", ai=True)
    ai_player["role"] = old_role
    ai_player["alive"] = old_alive
    ai_player["antidote"] = old_antidote
    ai_player["poison"] = old_poison
    ai_player["watch"] = old_watch
    ai_player["voted"] = old_voted
    ai_player["has_spoken_last_words"] = old_has_spoken_last_words
    
    for i, p in enumerate(room["players"]):
        if p["id"] == player_id:
            room["players"][i] = ai_player
            break
    
    if was_in_wolf_submitted:
        if player_id not in room["wolf_submitted"]:
            room["wolf_submitted"].append(player_id)
    if was_in_guard_submitted:
        if player_id not in room["guard_submitted"]:
            room["guard_submitted"].append(player_id)
    if was_in_seer_submitted:
        if player_id not in room["seer_submitted"]:
            room["seer_submitted"].append(player_id)
    if was_in_witch_anti:
        if player_id not in room["witch_anti_submitted"]:
            room["witch_anti_submitted"].append(player_id)
    if was_in_witch_poison:
        if player_id not in room["witch_poison_submitted"]:
            room["witch_poison_submitted"].append(player_id)
    if was_in_wolf_votes:
        if player_id not in room["wolf_votes"]:
            vote_value = room["wolf_votes"][player_id]
            room["wolf_votes"][player_id] = vote_value
    if was_in_wolf_finished:
        if player_id not in room["wolf_discuss_finished"]:
            room["wolf_discuss_finished"].append(player_id)
    
    room["log"].append(f"玩家 {old_name}({player_id}号) 离开了游戏，已被AI接管")
    
    return True

def ai_choose_target(room, exclude_wolf=True):
    candidates = []
    for p in room["players"]:
        if p["alive"]:
            if exclude_wolf and p["id"] in room["wolf_team"]:
                continue
            candidates.append(p["id"])
    if candidates:
        return random.choice(candidates)
    return None

def process_wolf_voting(room):
    if not room["wolf_votes"]:
        return None
    
    vote_count = {}
    for voter, target in room["wolf_votes"].items():
        if target is not None:
            vote_count[target] = vote_count.get(target, 0) + 1
    
    if not vote_count:
        return None
    
    max_votes = max(vote_count.values())
    top_targets = [t for t, c in vote_count.items() if c == max_votes]
    
    if len(top_targets) == 1:
        room["wolf_tie_notice"] = False
        return top_targets[0]
    else:
        room["wolf_tie_notice"] = True
        room["wolf_votes"] = {}
        room["wolf_discuss_finished"] = []
        return None

def auto_wolf_ai_action(room):
    """AI狼人自动行动 - 只在没有真人狼人时才行动"""
    alive_wolves = [p for p in room["players"] if p["alive"] and p["role"] == "werewolf"]
    ai_wolves = [p for p in alive_wolves if p["ai"]]
    player_wolves = [p for p in alive_wolves if not p["ai"]]
    
    # 如果有真人狼人，AI完全不行动（不发言、不投票）
    if len(player_wolves) > 0:
        return
    
    # 以下只在没有真人狼人时才执行
    ai_mode = room.get("ai_mode", "simple")
    
    # 1. AI狼人发送讨论消息（智能模式）
    if ai_mode == "smart":
        for p in ai_wolves:
            if p["id"] not in room["wolf_discuss_finished"]:
                if random.random() < 0.4:
                    speak = get_ai_wolf_discuss_speak(room, p, room["round"])
                    if speak:
                        room["wolf_discuss_messages"].append({
                            "sender_id": p["id"],
                            "sender_name": p["name"],
                            "message": speak,
                            "time": datetime.now().strftime("%H:%M:%S")
                        })
    
    # 2. AI狼人投票选择目标
    for p in ai_wolves:
        if p["id"] not in room["wolf_votes"]:
            target = get_ai_wolf_target(room, p)
            if target:
                room["wolf_votes"][p["id"]] = target
                room["wolf_submitted"].append(p["id"])
                room["log"].append(f"🐺 AI狼人 {p['id']}号 投票给了 {target}号")
    
    # 3. AI自动完成讨论
    for p in ai_wolves:
        if p["id"] not in room["wolf_discuss_finished"] and p["id"] in room["wolf_votes"]:
            room["wolf_discuss_finished"].append(p["id"])
    
    all_voted = all(p["id"] in room["wolf_votes"] for p in ai_wolves)
    all_finished = all(p["id"] in room["wolf_discuss_finished"] for p in ai_wolves)
    
    if all_voted and all_finished and room["wolf_target"] is None:
        target = process_wolf_voting(room)
        if target:
            room["wolf_target"] = target
            room["log"].append(f"🐺 AI狼人投票结束，目标：{target}号")

def check_game_end(room):
    wolf_alive = 0
    good_alive = 0
    for p in room["players"]:
        if p["alive"]:
            if p["role"] == "werewolf":
                wolf_alive += 1
            else:
                good_alive += 1
    if wolf_alive == 0:
        room["state"] = "end"
        room["log"].append("游戏结束！好人阵营获胜！")
        room["game_end_time"] = datetime.now()
        return True
    elif wolf_alive >= good_alive:
        room["state"] = "end"
        room["log"].append("游戏结束！狼人阵营获胜！")
        room["game_end_time"] = datetime.now()
        return True
    return False

def all_wolves_submitted(room):
    wolf_ids = [p["id"] for p in room["players"] if p["alive"] and p["role"] == "werewolf"]
    for wid in wolf_ids:
        if wid not in room["wolf_submitted"]:
            return False
    return True

def all_guards_submitted(room):
    guard_ids = [p["id"] for p in room["players"] if p["alive"] and p["role"] == "guard"]
    for gid in guard_ids:
        if gid not in room["guard_submitted"]:
            return False
    return True

def all_witches_submitted(room):
    witch_ids = [p["id"] for p in room["players"] if p["alive"] and p["role"] == "witch"]
    for wid in witch_ids:
        if wid not in room["witch_anti_submitted"] and wid not in room["witch_poison_submitted"]:
            player = None
            for p in room["players"]:
                if p["id"] == wid:
                    player = p
                    break
            if player and (player["antidote"] or player["poison"]):
                return False
    return True

def all_seers_submitted(room):
    seer_ids = [p["id"] for p in room["players"] if p["alive"] and p["role"] == "seer"]
    for sid in seer_ids:
        if sid not in room["seer_submitted"]:
            return False
    return True

def all_voted(room):
    alive_count = len([p for p in room["players"] if p["alive"]])
    return len(room["votes"]) >= alive_count

def all_hunter_shot(room):
    if room["hunter_waiting"]:
        return room["hunter_shot"] is not None
    return True

def check_and_wait_for_last_words(room, eliminated_players):
    if not eliminated_players:
        return False
    
    need_last_words = []
    for pid in eliminated_players:
        player = None
        for p in room["players"]:
            if p["id"] == pid:
                player = p
                break
        if player and not player["ai"] and not player.get("has_spoken_last_words", False):
            if str(pid) not in room["last_words"]:
                need_last_words.append(pid)
    
    if need_last_words:
        room["waiting_for_last_words"] = True
        room["players_need_last_words"] = need_last_words
        room["last_words_timeout"] = datetime.now()
        player_names = []
        for pid in need_last_words:
            for p in room["players"]:
                if p["id"] == pid:
                    player_names.append(f"{p['name']}({pid}号)")
                    break
        room["log"].append(f"📝 请 {', '.join(player_names)} 发表遗言（30秒内）")
        return True
    
    return False

def check_and_delete_room(code):
    if code not in game_rooms:
        return
    
    room = game_rooms[code]
    
    if not room.get("marked_for_deletion", False):
        room["marked_for_deletion"] = True
        threading.Timer(600, lambda: force_delete_room(code)).start()
    
    real_players = [p for p in room["players"] if not p["ai"]]
    real_player_ids = [p["id"] for p in real_players]
    
    all_left = all(pid in room["players_left_game"] for pid in real_player_ids)
    
    if all_left:
        del game_rooms[code]
        print(f"房间 {code} 已自动删除")

def force_delete_room(code):
    if code in game_rooms:
        del game_rooms[code]
        print(f"房间 {code} 已强制删除")

def process_ai_actions(room):
    for p in room["players"]:
        if not p["ai"]:
            continue
        
        if room["phase"] == "hunter_shot" and p["role"] == "hunter" and not p["alive"]:
            if room.get("hunter_waiting", False) and room.get("hunter_shot") is None:
                candidates = [pid for pid in room["alive"] if pid != p["id"]]
                if candidates:
                    target = random.choice(candidates)
                    room["hunter_shot"] = target
                else:
                    room["hunter_shot"] = 0
            continue
        
        if not p["alive"]:
            continue
        
        if room["phase"] == "wolf_discuss" and p["role"] == "werewolf":
            pass
            
        elif room["phase"] == "guard_check" and p["role"] == "guard":
            if p["id"] not in room["guard_submitted"]:
                candidates = [pid for pid in room["alive"] if pid != room["guard_last_target"]]
                if candidates:
                    target = random.choice(candidates)
                else:
                    target = random.choice(room["alive"]) if room["alive"] else None
                if target:
                    room["guard_target"] = target
                    room["guard_last_target"] = target
                room["guard_submitted"].append(p["id"])
                
        elif room["phase"] == "seer_check" and p["role"] == "seer":
            if p["id"] not in room["seer_submitted"]:
                target = ai_choose_target(room, exclude_wolf=False)
                if target:
                    result = "狼人"
                    for pp in room["players"]:
                        if pp["id"] == target and pp["role"] != "werewolf":
                            result = "好人"
                            break
                    if str(p["id"]) not in room["seer_log"]:
                        room["seer_log"][str(p["id"])] = {}
                    room["seer_log"][str(p["id"])][str(target)] = result
                room["seer_submitted"].append(p["id"])
                
        elif room["phase"] == "witch_discuss" and p["role"] == "witch":
            if p["id"] not in room["witch_anti_submitted"] and p["id"] not in room["witch_poison_submitted"]:
                if p["antidote"] and not room["antidote_used"] and room.get("wolf_target"):
                    if random.random() < 0.5:
                        room["antidote_used"] = True
                        room["protected"] = room["wolf_target"]
                        p["antidote"] = False
                        room["witch_anti_submitted"].append(p["id"])
                        continue
                if p["poison"] and not room["poison_used"] and room["round"] >= 2:
                    if random.random() < 0.3:
                        target = ai_choose_target(room, exclude_wolf=False)
                        if target:
                            room["poison_used"] = True
                            room["poison_target"] = target
                            p["poison"] = False
                            room["witch_poison_submitted"].append(p["id"])
                            continue
                room["witch_anti_submitted"].append(p["id"])
                
        elif room["phase"] == "speak" and room["speak_now"] < len(room["speak_list"]):
            current_speaker = room["speak_list"][room["speak_now"]]
            if p["id"] == current_speaker:
                rkey = str(room["round"])
                if rkey not in room["speak_log"]:
                    room["speak_log"][rkey] = {}
                
                ai_mode = room.get("ai_mode", "simple")
                
                if ai_mode == "smart":
                    smart_speak = get_ai_smart_speak(room, p, room["round"])
                    if smart_speak:
                        room["speak_log"][rkey][str(p["id"])] = "🤖 " + smart_speak
                    else:
                        room["speak_log"][rkey][str(p["id"])] = "🤖 无"
                else:
                    room["speak_log"][rkey][str(p["id"])] = "🤖 无"
                
                room["speak_now"] += 1
                room["log"].append(f"💬 {p['id']}号发言完毕")
                
        elif room["phase"] == "voting" and not p["voted"]:
            candidates = [pp["id"] for pp in room["players"] if pp["alive"] and pp["id"] != p["id"]]
            if candidates:
                target = random.choice(candidates)
                room["votes"][str(p["id"])] = target
                p["voted"] = True

def try_advance(code):
    if code not in game_rooms:
        return
    room = game_rooms[code]
    if room["state"] == "end":
        return

    if room.get("waiting_for_last_words", False):
        all_done = True
        for pid in room["players_need_last_words"]:
            if str(pid) not in room["last_words"]:
                player_has_spoken = False
                for p in room["players"]:
                    if p["id"] == pid and p.get("has_spoken_last_words", False):
                        player_has_spoken = True
                        break
                if not player_has_spoken:
                    all_done = False
                    break
        
        timeout = False
        if room["last_words_timeout"]:
            timeout = (datetime.now() - room["last_words_timeout"]).total_seconds() > 30
        
        if all_done or timeout:
            if timeout:
                room["log"].append("⏰ 遗言时间到，继续游戏")
            room["waiting_for_last_words"] = False
            room["players_need_last_words"] = []
            room["last_words_timeout"] = None
        else:
            return

    if room["phase"] == "wolf_discuss":
        auto_wolf_ai_action(room)
    
    process_ai_actions(room)
    phase = room["phase"]
    
    has_guard = any(p["role"] == "guard" for p in room["players"])
    has_seer = any(p["role"] == "seer" for p in room["players"])
    has_witch = any(p["role"] == "witch" for p in room["players"])

    if phase == "wolf_discuss":
        alive_wolves = [p for p in room["players"] if p["alive"] and p["role"] == "werewolf"]
        player_wolves = [p for p in alive_wolves if not p["ai"]]
        
        # 检查超时（2分钟）
        if room["time_start"]:
            elapsed = (datetime.now() - room["time_start"]).total_seconds()
            if elapsed > 120 and len(player_wolves) > 0:
                for p in player_wolves:
                    if p["id"] not in room["wolf_votes"]:
                        room["wolf_votes"][p["id"]] = None
                        room["wolf_discuss_finished"].append(p["id"])
                        room["log"].append(f"⏰ 狼人 {p['id']}号 超时未投票，自动跳过")
        
        if len(player_wolves) > 0:
            all_player_voted = all(p["id"] in room["wolf_votes"] for p in player_wolves)
            all_player_finished = all(p["id"] in room["wolf_discuss_finished"] for p in player_wolves)
            
            if all_player_voted and all_player_finished:
                target = process_wolf_voting(room)
                if target:
                    room["wolf_target"] = target
                    for p in alive_wolves:
                        if p["id"] not in room["wolf_submitted"]:
                            room["wolf_submitted"].append(p["id"])
                    if has_guard:
                        room["phase"] = "guard_check"
                        room["guard_submitted"] = []
                        room["time_start"] = datetime.now()
                    elif has_seer:
                        room["phase"] = "seer_check"
                        room["seer_submitted"] = []
                        room["time_start"] = datetime.now()
                    elif has_witch:
                        room["phase"] = "witch_discuss"
                        room["witch_anti_submitted"] = []
                        room["witch_poison_submitted"] = []
                        room["time_start"] = datetime.now()
                    else:
                        room["phase"] = "night_result"
        else:
            if room["wolf_target"] is not None and len(room["wolf_submitted"]) == len(alive_wolves):
                if has_guard:
                    room["phase"] = "guard_check"
                    room["guard_submitted"] = []
                    room["time_start"] = datetime.now()
                elif has_seer:
                    room["phase"] = "seer_check"
                    room["seer_submitted"] = []
                    room["time_start"] = datetime.now()
                elif has_witch:
                    room["phase"] = "witch_discuss"
                    room["witch_anti_submitted"] = []
                    room["witch_poison_submitted"] = []
                    room["time_start"] = datetime.now()
                else:
                    room["phase"] = "night_result"

    elif phase == "guard_check":
        if all_guards_submitted(room):
            if has_seer:
                room["phase"] = "seer_check"
                room["seer_submitted"] = []
                room["time_start"] = datetime.now()
            elif has_witch:
                room["phase"] = "witch_discuss"
                room["witch_anti_submitted"] = []
                room["witch_poison_submitted"] = []
                room["time_start"] = datetime.now()
            else:
                room["phase"] = "night_result"

    elif phase == "seer_check":
        if all_seers_submitted(room):
            if has_witch:
                room["phase"] = "witch_discuss"
                room["witch_anti_submitted"] = []
                room["witch_poison_submitted"] = []
                room["time_start"] = datetime.now()
            else:
                room["phase"] = "night_result"

    elif phase == "witch_discuss":
        if all_witches_submitted(room):
            room["phase"] = "night_result"

    elif phase == "night_result":
        out_players = set()
        
        wolf_kill_target = room["wolf_target"]
        
        is_guarded = (room["guard_target"] == wolf_kill_target)
        is_protected = (room["protected"] == wolf_kill_target)
        
        if is_guarded and is_protected:
            out_players.add(wolf_kill_target)
            room["log"].append(f"⚠️ {wolf_kill_target}号被同守同救，遗憾出局")
        elif is_guarded or is_protected:
            pass
        elif wolf_kill_target:
            out_players.add(wolf_kill_target)
        
        if room["poison_target"]:
            out_players.add(room["poison_target"])
        
        if out_players:
            for pid in out_players:
                for p in room["players"]:
                    if p["id"] == pid:
                        p["alive"] = False
                        if pid in room["alive"]:
                            room["alive"].remove(pid)
                        p["watch"] = True
                        room["log"].append(f"❌ {pid}号玩家出局")
            
            need_wait = check_and_wait_for_last_words(room, list(out_players))
            if need_wait:
                return
            
            check_game_end(room)
        else:
            room["log"].append("🌙 昨晚是平安夜")
        
        if room["state"] == "end":
            return
        
        room["phase"] = "speak"
        room["speak_list"] = [p["id"] for p in room["players"] if p["alive"]]
        random.shuffle(room["speak_list"])
        room["speak_now"] = 0
        room["time_start"] = datetime.now()
        room["log"].append("💬 开始发言")

    elif phase == "speak":
        if room["speak_now"] >= len(room["speak_list"]):
            room["phase"] = "voting"
            room["votes"] = {}
            for p in room["players"]:
                p["voted"] = False
            room["time_start"] = datetime.now()
            room["log"].append("🗳️ 发言结束，开始投票")

    elif phase == "voting":
        if all_voted(room):
            vote_count = {}
            for vid, target in room["votes"].items():
                vote_count[target] = vote_count.get(target, 0) + 1
            if vote_count:
                max_votes = max(vote_count.values())
                top = [p for p, c in vote_count.items() if c == max_votes]
                eliminated = random.choice(top)
                
                is_hunter = False
                for p in room["players"]:
                    if p["id"] == eliminated and p["role"] == "hunter":
                        is_hunter = True
                        break
                
                for p in room["players"]:
                    if p["id"] == eliminated:
                        p["alive"] = False
                        if eliminated in room["alive"]:
                            room["alive"].remove(eliminated)
                        p["watch"] = True
                        room["log"].append(f"🚫 {eliminated}号被放逐")
                        break
                
                if is_hunter and room["state"] != "end":
                    room["phase"] = "hunter_shot"
                    room["hunter_waiting"] = True
                    room["hunter_shot"] = None
                    room["time_start"] = datetime.now()
                    room["log"].append(f"🔫 {eliminated}号猎人可以发起反击")
                else:
                    need_wait = check_and_wait_for_last_words(room, [eliminated])
                    if need_wait:
                        return
                    
                    check_game_end(room)
                    if room["state"] == "end":
                        return
                    room["round"] += 1
                    room["phase"] = "wolf_discuss"
                    room["wolf_target"] = None
                    room["wolf_submitted"] = []
                    room["wolf_votes"] = {}
                    room["wolf_discuss_finished"] = []
                    room["wolf_discuss_messages"] = []
                    room["wolf_tie_notice"] = False
                    room["guard_target"] = None
                    room["protected"] = None
                    room["poison_target"] = None
                    room["votes"] = {}
                    room["antidote_used"] = False
                    room["poison_used"] = False
                    room["guard_submitted"] = []
                    room["time_start"] = datetime.now()
                    room["log"].append(f"🌙 第{room['round']}轮：天黑请闭眼")

    elif phase == "hunter_shot":
        if all_hunter_shot(room):
            if room["hunter_shot"] is not None and room["hunter_shot"] != 0:
                target = room["hunter_shot"]
                for p in room["players"]:
                    if p["id"] == target:
                        p["alive"] = False
                        if target in room["alive"]:
                            room["alive"].remove(target)
                        p["watch"] = True
                        room["log"].append(f"🎯 猎人反击带走{target}号")
                        break
                
                need_wait = check_and_wait_for_last_words(room, [target])
                if need_wait:
                    room["hunter_waiting"] = False
                    room["hunter_shot"] = None
                    return
            
            check_game_end(room)
            if room["state"] == "end":
                return
            room["round"] += 1
            room["phase"] = "wolf_discuss"
            room["wolf_target"] = None
            room["wolf_submitted"] = []
            room["wolf_votes"] = {}
            room["wolf_discuss_finished"] = []
            room["wolf_discuss_messages"] = []
            room["wolf_tie_notice"] = False
            room["guard_target"] = None
            room["protected"] = None
            room["poison_target"] = None
            room["votes"] = {}
            room["antidote_used"] = False
            room["poison_used"] = False
            room["guard_submitted"] = []
            room["hunter_waiting"] = False
            room["hunter_shot"] = None
            room["time_start"] = datetime.now()
            room["log"].append(f"🌙 第{room['round']}轮：天黑请闭眼")

def start_timer(code, seconds, callback):
    if code in timers:
        timers[code].cancel()
    t = threading.Timer(seconds, callback, args=[code])
    t.daemon = True
    t.start()
    timers[code] = t

def auto_check_loop(code):
    if code not in game_rooms:
        return
    try_advance(code)
    
    room = game_rooms[code]
    
    if room["state"] == "end":
        check_and_delete_room(code)
    
    if room["state"] != "end":
        start_timer(code, 2, auto_check_loop)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/create', methods=['GET', 'POST'])
def create():
    if request.method == 'GET':
        return render_template('create.html')
    global next_player_id
    
    next_player_id = 1
    
    name = request.form.get('name', '玩家')
    total = int(request.form.get('total', 8))
    ai_mode = request.form.get('ai_mode', 'simple')
    
    if total not in ROLE_CONFIG:
        return "人数错误，请选择6-12人"
    room = make_room(total, ai_mode)
    room["players"].append(make_player(next_player_id, name))
    room["real"] = 1
    room["host"] = next_player_id
    current_pid = next_player_id
    next_player_id += 1
    game_rooms[room["code"]] = room
    return render_template('room.html', code=room["code"], pid=current_pid, name=name, host=True)

@app.route('/join', methods=['GET', 'POST'])
def join():
    if request.method == 'GET':
        return render_template('join.html')
    global next_player_id
    name = request.form.get('name', '玩家')
    code = request.form.get('code', '')
    if code not in game_rooms:
        return render_template('join.html', error="房间不存在")
    room = game_rooms[code]
    if room["state"] != "waiting":
        return render_template('join.html', error="游戏已开始")
    if room["real"] >= room["total"]:
        return render_template('join.html', error="房间已满")
    pid = next_player_id
    next_player_id += 1
    room["players"].append(make_player(pid, name))
    room["real"] += 1
    return render_template('room.html', code=code, pid=pid, name=name, host=False)

@app.route('/join_runtime', methods=['POST'])
def join_runtime():
    global next_player_id
    data = request.get_json()
    name = data.get('name', '玩家')
    code = data.get('code', '')
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在", "success": False})
    
    room = game_rooms[code]
    
    if room["state"] == "waiting":
        return jsonify({"error": "游戏尚未开始，请从普通加入入口进入", "success": False})
    
    if room["state"] == "end":
        return jsonify({"error": "游戏已结束", "success": False, "room_closed": True})
    
    replaceable_ais = [p for p in room["players"] if p["ai"]]
    
    if not replaceable_ais:
        return jsonify({"error": "AI不够替换，没有空闲AI位置", "success": False, "no_ai": True})
    
    target_ai = random.choice(replaceable_ais)
    old_ai_id = target_ai["id"]
    old_ai_name = target_ai["name"]
    ai_role = target_ai["role"]
    ai_alive = target_ai["alive"]
    ai_antidote = target_ai["antidote"]
    ai_poison = target_ai["poison"]
    ai_watch = target_ai["watch"]
    
    was_in_wolf_submitted = old_ai_id in room["wolf_submitted"]
    was_in_seer_submitted = old_ai_id in room["seer_submitted"]
    was_in_witch_anti = old_ai_id in room["witch_anti_submitted"]
    was_in_witch_poison = old_ai_id in room["witch_poison_submitted"]
    was_voted = str(old_ai_id) in room["votes"]
    was_in_wolf_votes = old_ai_id in room["wolf_votes"]
    was_in_wolf_finished = old_ai_id in room["wolf_discuss_finished"]
    was_in_guard_submitted = old_ai_id in room.get("guard_submitted", [])
    
    old_ai_id_str = str(old_ai_id)
    new_id = old_ai_id
    
    new_player = make_player(new_id, name, ai=False)
    new_player["role"] = ai_role
    new_player["alive"] = ai_alive
    new_player["antidote"] = ai_antidote
    new_player["poison"] = ai_poison
    new_player["watch"] = ai_watch
    
    for i, p in enumerate(room["players"]):
        if p["id"] == old_ai_id:
            room["players"][i] = new_player
            break
    
    if ai_alive and old_ai_id in room["alive"]:
        pass
    elif ai_alive:
        room["alive"].append(new_id)
    
    if ai_role == "werewolf" and old_ai_id in room["wolf_team"]:
        pass
    
    if was_in_wolf_submitted:
        if new_id not in room["wolf_submitted"]:
            room["wolf_submitted"].append(new_id)
    if was_in_seer_submitted:
        if new_id not in room["seer_submitted"]:
            room["seer_submitted"].append(new_id)
    if was_in_witch_anti:
        if new_id not in room["witch_anti_submitted"]:
            room["witch_anti_submitted"].append(new_id)
    if was_in_witch_poison:
        if new_id not in room["witch_poison_submitted"]:
            room["witch_poison_submitted"].append(new_id)
    if was_in_wolf_votes:
        if new_id not in room["wolf_votes"]:
            vote_value = room["wolf_votes"][old_ai_id]
            room["wolf_votes"][new_id] = vote_value
    if was_in_wolf_finished:
        if new_id not in room["wolf_discuss_finished"]:
            room["wolf_discuss_finished"].append(new_id)
    if was_in_guard_submitted:
        if new_id not in room["guard_submitted"]:
            room["guard_submitted"].append(new_id)
    
    if was_voted:
        if str(new_id) not in room["votes"]:
            vote_value = room["votes"][old_ai_id_str]
            room["votes"][str(new_id)] = vote_value
            del room["votes"][old_ai_id_str]
    
    for vid, target in list(room["votes"].items()):
        if target == old_ai_id:
            room["votes"][vid] = new_id
    
    if room.get("wolf_target") == old_ai_id:
        room["wolf_target"] = new_id
    if room.get("protected") == old_ai_id:
        room["protected"] = new_id
    if room.get("poison_target") == old_ai_id:
        room["poison_target"] = new_id
    if room.get("guard_target") == old_ai_id:
        room["guard_target"] = new_id
    if room.get("guard_last_target") == old_ai_id:
        room["guard_last_target"] = new_id
    
    if old_ai_id in room["speak_list"]:
        idx = room["speak_list"].index(old_ai_id)
        room["speak_list"][idx] = new_id
    
    for round_key in room["speak_log"]:
        if old_ai_id_str in room["speak_log"][round_key]:
            content = room["speak_log"][round_key][old_ai_id_str]
            del room["speak_log"][round_key][old_ai_id_str]
            room["speak_log"][round_key][str(new_id)] = content
    
    for seer_id in room["seer_log"]:
        if old_ai_id_str in room["seer_log"][seer_id]:
            result = room["seer_log"][seer_id][old_ai_id_str]
            del room["seer_log"][seer_id][old_ai_id_str]
            room["seer_log"][seer_id][str(new_id)] = result
    
    if str(old_ai_id) in room["seer_log"]:
        content = room["seer_log"][str(old_ai_id)]
        del room["seer_log"][str(old_ai_id)]
        room["seer_log"][str(new_id)] = content
    
    room["log"].append(f"👤 {name} 加入游戏，替换了AI玩家 {old_ai_name}({old_ai_id}号)")
    
    return jsonify({
        "success": True, 
        "pid": new_id, 
        "name": name,
        "replaced_ai_id": old_ai_id,
        "replaced_ai_name": old_ai_name,
        "role": ai_role,
        "role_name": ROLE_NAMES.get(ai_role, ai_role),
        "alive": ai_alive
    })

@app.route('/send_wolf_message', methods=['POST'])
def send_wolf_message():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    message = data.get('message', '')
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["role"] != "werewolf" or not player["alive"]:
        return jsonify({"error": "只有存活的狼人可以发送消息"})
    
    if room["phase"] != "wolf_discuss":
        return jsonify({"error": "当前不是狼人讨论阶段"})
    
    if pid in room["wolf_discuss_finished"]:
        return jsonify({"error": "你已完成讨论，不能继续发言"})
    
    room["wolf_discuss_messages"].append({
        "sender_id": pid,
        "sender_name": player["name"],
        "message": message,
        "time": datetime.now().strftime("%H:%M:%S")
    })
    
    if len(room["wolf_discuss_messages"]) > 50:
        room["wolf_discuss_messages"] = room["wolf_discuss_messages"][-50:]
    
    return jsonify({"success": True})

@app.route('/finish_wolf_discuss', methods=['POST'])
def finish_wolf_discuss():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["role"] != "werewolf" or not player["alive"]:
        return jsonify({"error": "只有存活的狼人可以完成讨论"})
    
    if room["phase"] != "wolf_discuss":
        return jsonify({"error": "当前不是狼人讨论阶段"})
    
    if pid in room["wolf_discuss_finished"]:
        return jsonify({"error": "你已经完成讨论"})
    
    if pid not in room["wolf_votes"]:
        return jsonify({"error": "请先选择目标再完成讨论"})
    
    room["wolf_discuss_finished"].append(pid)
    
    return jsonify({"success": True, "finished_count": len(room["wolf_discuss_finished"])})

@app.route('/wolf_vote', methods=['POST'])
def wolf_vote():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    target = data.get('target', 0)
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["role"] != "werewolf" or not player["alive"]:
        return jsonify({"error": "只有存活的狼人可以投票"})
    
    if room["phase"] != "wolf_discuss":
        return jsonify({"error": "当前不是狼人讨论阶段"})
    
    target_player = None
    for p in room["players"]:
        if p["id"] == target:
            target_player = p
            break
    
    if not target_player or not target_player["alive"]:
        return jsonify({"error": "目标不存在或已出局"})
    
    room["wolf_votes"][pid] = target
    
    return jsonify({"success": True, "current_vote": target})

@app.route('/guard_vote', methods=['POST'])
def guard_vote():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    target = data.get('target', 0)
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["role"] != "guard" or not player["alive"]:
        return jsonify({"error": "只有存活的守卫可以守护"})
    
    if room["phase"] != "guard_check":
        return jsonify({"error": "当前不是守卫行动阶段"})
    
    if target == room["guard_last_target"]:
        return jsonify({"error": "不能连续两晚守护同一人"})
    
    target_player = None
    for p in room["players"]:
        if p["id"] == target:
            target_player = p
            break
    
    if not target_player or not target_player["alive"]:
        return jsonify({"error": "目标不存在或已出局"})
    
    room["guard_target"] = target
    room["guard_last_target"] = target
    room["guard_submitted"].append(pid)
    
    return jsonify({"success": True, "current_target": target})

@app.route('/get_wolf_messages/<code>/<int:pid>')
def get_wolf_messages(code, pid):
    if code not in game_rooms:
        return jsonify({"error": "no room"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["role"] != "werewolf":
        return jsonify({"messages": [], "is_wolf": False})
    
    alive_wolves = [p for p in room["players"] if p["alive"] and p["role"] == "werewolf"]
    
    return jsonify({
        "messages": room["wolf_discuss_messages"],
        "is_wolf": True,
        "phase": room["phase"],
        "my_vote": room["wolf_votes"].get(pid),
        "my_finished": pid in room["wolf_discuss_finished"],
        "all_finished_count": len(room["wolf_discuss_finished"]),
        "total_wolves": len(alive_wolves),
        "wolf_target_set": room["wolf_target"] is not None,
        "wolf_votes": room["wolf_votes"],
        "wolf_tie_notice": room.get("wolf_tie_notice", False)
    })

@app.route('/room_state/<code>')
def room_state(code):
    if code not in game_rooms:
        return {"error": "no room"}
    room = game_rooms[code]
    plist = [{"id": p["id"], "name": p["name"], "ai": p["ai"]} for p in room["players"]]
    return {"players": plist, "real": room["real"], "total": room["total"], "host": room["host"], "state": room["state"]}

@app.route('/start_game', methods=['POST'])
def start_game():
    global next_player_id
    code = request.form.get('code', '')
    pid = int(request.form.get('pid', 0))
    if code not in game_rooms:
        return "房间不存在"
    room = game_rooms[code]
    if pid != room["host"]:
        return "只有房主可以开始"
    
    total = room["total"]
    current_player_count = len(room["players"])
    need_ai = total - current_player_count
    
    for i in range(need_ai):
        room["players"].append(make_player(next_player_id, "AI" + str(i+1), ai=True))
        next_player_id += 1
    
    roles = list(ROLE_CONFIG[total])
    random.shuffle(roles)
    
    if len(roles) != len(room["players"]):
        return f"角色数量({len(roles)})与玩家数量({len(room['players'])})不匹配"
    
    for i, p in enumerate(room["players"]):
        p["role"] = roles[i]
        if roles[i] == "werewolf":
            room["wolf_team"].append(p["id"])
        if roles[i] == "witch":
            p["antidote"] = True
            p["poison"] = True
    
    room["alive"] = [p["id"] for p in room["players"]]
    room["state"] = "night"
    room["round"] = 1
    room["phase"] = "wolf_discuss"
    room["wolf_submitted"] = []
    room["wolf_votes"] = {}
    room["wolf_discuss_finished"] = []
    room["wolf_discuss_messages"] = []
    room["wolf_tie_notice"] = False
    room["guard_target"] = None
    room["guard_last_target"] = None
    room["guard_submitted"] = []
    room["time_start"] = datetime.now()
    room["log"].append("🐺 游戏开始！天黑请闭眼。")
    start_timer(code, 2, auto_check_loop)
    
    return redirect(f'/game_redirect/{code}/{pid}')

@app.route('/game_redirect/<code>/<int:pid>')
def game_redirect(code, pid):
    if code not in game_rooms:
        return render_template('index.html')
    room = game_rooms[code]
    player_exists = any(p["id"] == pid for p in room["players"])
    if not player_exists:
        return render_template('index.html')
    return render_template('game.html', code=code, pid=pid)

@app.route('/game_state/<code>/<int:pid>')
def game_state(code, pid):
    if code not in game_rooms:
        return {"error": "no room"}
    room = game_rooms[code]
    my_info = None
    for p in room["players"]:
        if p["id"] == pid:
            my_info = {"id": p["id"], "name": p["name"], "role": p["role"],
                       "role_name": ROLE_NAMES.get(p["role"], ""), "alive": p["alive"],
                       "ai": p["ai"], "antidote": p["antidote"], "poison": p["poison"],
                       "watch": p["watch"], "has_spoken_last_words": p.get("has_spoken_last_words", False)}
            break
    
    if my_info is None:
        return {"error": "player not found", "redirect": True}
    
    alive_list = []
    all_players_info = []
    for p in room["players"]:
        info = {"id": p["id"], "name": p["name"], "alive": p["alive"], "ai": p["ai"],
                "role": p["role"], "role_name": ROLE_NAMES.get(p["role"], "")}
        all_players_info.append(info)
        if p["alive"]:
            alive_list.append({"id": p["id"], "name": p["name"], "ai": p["ai"]})
    seer_data = room["seer_log"].get(str(pid), {})
    speak_data = room["speak_log"].get(str(room["round"]), {})
    all_speak = room["speak_log"]
    wolf_list = room["wolf_team"] if my_info and my_info["role"] == "werewolf" else []
    my_submitted = False
    if room["phase"] == "wolf_discuss" and pid in room["wolf_submitted"]:
        my_submitted = True
    if room["phase"] == "guard_check" and pid in room.get("guard_submitted", []):
        my_submitted = True
    if room["phase"] == "seer_check" and pid in room["seer_submitted"]:
        my_submitted = True
    if room["phase"] == "witch_discuss" and (pid in room["witch_anti_submitted"] or pid in room["witch_poison_submitted"]):
        my_submitted = True
    if room["phase"] == "voting" and str(pid) in room["votes"]:
        my_submitted = True

    wolf_target_info = None
    if room["wolf_target"] is not None:
        target_name = ""
        for p in room["players"]:
            if p["id"] == room["wolf_target"]:
                target_name = p["name"]
                break
        wolf_target_info = {"id": room["wolf_target"], "name": target_name}

    is_end = room["state"] == "end"
    winner = ""
    if is_end:
        last_log = room["log"][-1] if room["log"] else ""
        winner = "good" if "好人" in last_log else "wolf"

    has_guard = any(p["role"] == "guard" for p in room["players"])
    has_hunter = any(p["role"] == "hunter" for p in room["players"])
    has_seer = any(p["role"] == "seer" for p in room["players"])
    has_witch = any(p["role"] == "witch" for p in room["players"])

    show_last_words = False
    if not my_info["alive"] and not my_info.get("has_spoken_last_words", False):
        if str(pid) not in room["last_words"]:
            show_last_words = True

    return {"state": room["state"], "phase": room["phase"], "round": room["round"],
            "me": my_info, "alive": alive_list, "all": all_players_info,
            "seer": seer_data, "speak_log": speak_data, "all_speak": all_speak,
            "speak_list": room["speak_list"], "speak_now": room["speak_now"],
            "log": room["log"][-15:], "wolf_team": wolf_list,
            "wolf_target_info": wolf_target_info,
            "wolf_target_set": room["wolf_target"] is not None,
            "my_submitted": my_submitted,
            "is_end": is_end, "winner": winner,
            "hunter_waiting": room.get("hunter_waiting", False),
            "hunter_shot": room.get("hunter_shot"),
            "last_words": room.get("last_words", {}),
            "guard_last_target": room.get("guard_last_target"),
            "has_guard": has_guard,
            "has_hunter": has_hunter,
            "has_seer": has_seer,
            "has_witch": has_witch,
            "show_last_words": show_last_words}

@app.route('/action', methods=['POST'])
def action():
    code = request.form.get('code', '')
    pid = int(request.form.get('pid', 0))
    act = request.form.get('act', '')
    target = int(request.form.get('target', 0))
    text = request.form.get('text', '')
    if code not in game_rooms:
        return {"ok": False}
    room = game_rooms[code]
    if act == "wolf_kill":
        room["wolf_target"] = target
        room["wolf_submitted"].append(pid)
    elif act == "guard_vote":
        if room["phase"] != "guard_check":
            return {"ok": False}
        if target == room["guard_last_target"]:
            return {"ok": False, "error": "不能连续两晚守护同一人"}
        target_player = None
        for p in room["players"]:
            if p["id"] == target:
                target_player = p
                break
        if not target_player or not target_player["alive"]:
            return {"ok": False}
        room["guard_target"] = target
        room["guard_last_target"] = target
        room["guard_submitted"].append(pid)
    elif act == "seer_check":
        result = "狼人"
        for p in room["players"]:
            if p["id"] == target and p["role"] != "werewolf":
                result = "好人"
                break
        if str(pid) not in room["seer_log"]:
            room["seer_log"][str(pid)] = {}
        room["seer_log"][str(pid)][str(target)] = result
        room["seer_submitted"].append(pid)
        room["log"].append("🔮 预言家查验了" + str(target) + "号")
    elif act == "witch_anti":
        if not room["antidote_used"]:
            room["antidote_used"] = True
            room["protected"] = room.get("wolf_target")
            for p in room["players"]:
                if p["id"] == pid:
                    p["antidote"] = False
                    break
        room["witch_anti_submitted"].append(pid)
    elif act == "witch_poison":
        if not room["poison_used"]:
            room["poison_used"] = True
            room["poison_target"] = target
            for p in room["players"]:
                if p["id"] == pid:
                    p["poison"] = False
                    break
        room["witch_poison_submitted"].append(pid)
    elif act == "witch_skip":
        room["witch_anti_submitted"].append(pid)
    elif act == "speak":
        rkey = str(room["round"])
        if rkey not in room["speak_log"]:
            room["speak_log"][rkey] = {}
        room["speak_log"][rkey][str(pid)] = text
        room["speak_now"] += 1
        room["log"].append(f"💬 {pid}号发言完毕")
    elif act == "vote":
        room["votes"][str(pid)] = target
        for p in room["players"]:
            if p["id"] == pid:
                p["voted"] = True
                break
    elif act == "hunter_shot":
        if room.get("hunter_waiting", False) and room.get("hunter_shot") is None:
            room["hunter_shot"] = target
            room["log"].append(f"🎯 猎人 {pid}号 发起反击带走 {target}号")
    try_advance(code)
    return {"ok": True}

@app.route('/leave_game', methods=['POST'])
def leave_game():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在", "success": False})
    
    room = game_rooms[code]
    
    success = replace_player_with_ai(room, pid)
    
    if success:
        return jsonify({"success": True, "message": "已由AI接管"})
    else:
        return jsonify({"error": "替换失败", "success": False})

@app.route('/leave_game_page', methods=['POST'])
def leave_game_page():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    
    if code not in game_rooms:
        return jsonify({"success": True})
    
    room = game_rooms[code]
    
    if pid not in room["players_left_game"]:
        room["players_left_game"].append(pid)
        room["log"].append(f"👋 玩家 {pid}号 离开了游戏页面")
    
    if room["state"] == "end":
        check_and_delete_room(code)
    
    return jsonify({"success": True})

@app.route('/send_last_words', methods=['POST'])
def send_last_words():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    words = data.get('words', '')
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["alive"]:
        return jsonify({"error": "只有出局的玩家可以留遗言"})
    
    if str(pid) in room["last_words"]:
        return jsonify({"error": "你已经留过遗言了"})
    
    room["last_words"][str(pid)] = words
    player["has_spoken_last_words"] = True
    room["log"].append(f"📝 {player['name']}({pid}号) 留下了遗言：{words}")
    
    if room.get("waiting_for_last_words", False):
        all_done = True
        for need_pid in room["players_need_last_words"]:
            if str(need_pid) not in room["last_words"]:
                for p in room["players"]:
                    if p["id"] == need_pid and not p.get("has_spoken_last_words", False):
                        all_done = False
                        break
        if all_done:
            room["waiting_for_last_words"] = False
            room["players_need_last_words"] = []
            try_advance(code)
    
    return jsonify({"success": True})

@app.route('/skip_last_words', methods=['POST'])
def skip_last_words():
    data = request.get_json()
    code = data.get('code', '')
    pid = data.get('pid', 0)
    
    if code not in game_rooms:
        return jsonify({"error": "房间不存在"})
    
    room = game_rooms[code]
    
    player = None
    for p in room["players"]:
        if p["id"] == pid:
            player = p
            break
    
    if not player or player["alive"]:
        return jsonify({"error": "只有出局的玩家可以留遗言"})
    
    if str(pid) in room["last_words"]:
        return jsonify({"error": "你已经留过遗言了"})
    
    player["has_spoken_last_words"] = True
    room["log"].append(f"📝 {player['name']}({pid}号) 选择了不留遗言")
    
    if room.get("waiting_for_last_words", False):
        all_done = True
        for need_pid in room["players_need_last_words"]:
            if str(need_pid) not in room["last_words"]:
                for p in room["players"]:
                    if p["id"] == need_pid and not p.get("has_spoken_last_words", False):
                        all_done = False
                        break
        if all_done:
            room["waiting_for_last_words"] = False
            room["players_need_last_words"] = []
            try_advance(code)
    
    return jsonify({"success": True})

@app.route('/check_end/<code>')
def check_end(code):
    if code not in game_rooms:
        return {"end": True, "winner": ""}
    room = game_rooms[code]
    if room["state"] == "end":
        last_log = room["log"][-1] if room["log"] else ""
        winner = "good" if "好人" in last_log else "wolf"
        return {"end": True, "winner": winner, "all_players": [
            {"id": p["id"], "name": p["name"], "role": p["role"],
             "role_name": ROLE_NAMES.get(p["role"], ""), "alive": p["alive"]}
            for p in room["players"]
        ]}
    return {"end": False, "winner": ""}

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    app.run(host='0.0.0.0', port=port, debug=False)