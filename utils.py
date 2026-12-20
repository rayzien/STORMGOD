import os
from dotenv import load_dotenv

load_dotenv()

PROJECT_NAME = os.getenv("PROJECT_NAME", "STORMGOD")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def read_config():
    config = {}
    config_path = os.path.join(BASE_DIR, "config.txt")
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        key, val = line.split("=", 1)
                        config[key.strip()] = val.strip()
        except Exception:
            pass

    # Overlay Supabase storm_config (tokens, API keys, settings) when enabled
    try:
        import supabase_db
        if supabase_db.is_enabled():
            remote = supabase_db.get_all_config()
            for k, v in remote.items():
                if v != "" or k not in config:
                    config[k] = v
        # Optional .env DISCORD_TOKEN takes precedence if the user chooses to keep it there
        env_token = supabase_db.get_env_discord_token()
        if env_token:
            config["token"] = env_token
    except Exception:
        pass

    return config

def write_config(config_dict):
    config_path = os.path.join(BASE_DIR, "config.txt")
    current = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        k, v = line.split("=", 1)
                        current[k.strip()] = v.strip()
        except Exception:
            pass
    current.update(config_dict)
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            for k, v in current.items():
                f.write(f"{k}={v}\n")
    except Exception as e:
        print(f"[{PROJECT_NAME}] Config write error: {e}")

    # Sync updated keys to Supabase storm_config when enabled
    try:
        import supabase_db
        if supabase_db.is_enabled() and config_dict:
            supabase_db.set_many_config(config_dict)
    except Exception:
        pass

self_info_cache = {}

def get_self_info(token):
    if not token:
        return {"id": "", "username": "", "global_name": ""}
    if token in self_info_cache:
        return self_info_cache[token]
    try:
        import requests
        headers = {"Authorization": token, "User-Agent": "Mozilla/5.0"}
        r = requests.get("https://discord.com/api/v9/users/@me", headers=headers, timeout=5)
        if r.status_code == 200:
            data = r.json()
            info = {
                "id": str(data.get('id', '')),
                "username": str(data.get('username', '')),
                "global_name": str(data.get('global_name', '') or data.get('username', ''))
            }
            self_info_cache[token] = info
            return info
    except Exception:
        pass
    return {"id": "", "username": "", "global_name": ""}

def get_self_id(token):
    return get_self_info(token).get("id", "")

def is_authorized(user_id, token=None):
    config = read_config()
    listener_id = config.get("listener_id", "self").strip()
    self_id = get_self_id(token) if token else ""
    user_id = str(user_id)
    
    if listener_id == "self":
        return user_id == self_id
    elif listener_id == "":
        return False
    else:
        allowed = [i.strip() for i in listener_id.split(",") if i.strip()]
        if "self" in allowed and self_id:
            allowed.append(self_id)
        return user_id in allowed

def is_developer(user_id):
    return str(user_id) == os.getenv("DEVELOPER_ID", "")

def log_to_nexus(name, rarity, account_id, image_url="", details="", bot_source="STORMGOD", status="success"):
    try:
        from web_server import add_log_structured
        add_log_structured(name, rarity, image_url, details, bot_source, status)
    except Exception:
        pass

def send_image_to_discord(token, channel_id, file_path, content="", components=None, auto_delete_delay=0):
    import requests, json, threading, time
    url = f"https://discord.com/api/v9/channels/{channel_id}/messages"
    headers = {"Authorization": token}
    try:
        with open(file_path, "rb") as f:
            files = {"file": ("response.png", f, "image/png")}
            payload = {}
            if content:
                payload["content"] = content
            if components:
                payload["components"] = components
            
            data = {"payload_json": json.dumps(payload)} if components else {"content": content}
            r = requests.post(url, headers=headers, files=files, data=data, timeout=10)
            if r.status_code not in [200, 201]:
                f.seek(0)
                r = requests.post(url, headers=headers, files={"file": ("response.png", f, "image/png")}, data={"content": content}, timeout=10)
            
            if r.status_code in [200, 201] and auto_delete_delay > 0:
                try:
                    msg_id = r.json().get("id")
                    if msg_id:
                        def delayed_del():
                            time.sleep(auto_delete_delay)
                            try:
                                requests.delete(f"https://discord.com/api/v9/channels/{channel_id}/messages/{msg_id}", headers=headers, timeout=5)
                            except Exception: pass
                        threading.Thread(target=delayed_del, daemon=True).start()
                except Exception: pass
            return r.status_code in [200, 201]
    except Exception as e:
        print(f"[{PROJECT_NAME}] send_image_to_discord exception: {e}")
        return False

def send_file_to_discord(token, channel_id, file_path, content="", filename=None, timeout=120):
    """
    Uploads an arbitrary media file (audio/video/etc.) to a Discord channel.
    Returns (success: bool, status_code: int, error_msg: str).
    """
    import requests, mimetypes
    url = f"https://discord.com/api/v9/channels/{channel_id}/messages"
    headers = {"Authorization": token}
    upload_name = filename or os.path.basename(file_path)
    mime_type = mimetypes.guess_type(upload_name)[0] or "application/octet-stream"
    try:
        with open(file_path, "rb") as f:
            files = {"file": (upload_name, f, mime_type)}
            data = {"content": content} if content else {}
            r = requests.post(url, headers=headers, files=files, data=data, timeout=timeout)
            if r.status_code in [200, 201]:
                return True, r.status_code, ""
            return False, r.status_code, r.text[:240]
    except Exception as e:
        print(f"[{PROJECT_NAME}] send_file_to_discord exception: {e}")
        return False, 0, str(e)
