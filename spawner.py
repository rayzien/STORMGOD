import os
import time
import random
from utils import read_config, send_text_to_discord, write_config
from web_server import add_log

# SIGNATURE: DEPLOYED_BY_RAYZIEN_SPECIALIZED_SPAWNER_8F3B92

PROJECT_NAME = os.getenv("PROJECT_NAME", "STORMGOD")

def run_spammer(bot, token, stop_event=None):
    wordlist = []
    messages_file = os.path.join("messages", "spam_messages.txt")
    if os.path.exists(messages_file):
        try:
            with open(messages_file, "r", encoding="utf-8") as f:
                wordlist = [line.strip() for line in f if line.strip()]
        except Exception:
            wordlist = []
            
    if not wordlist:
        wordlist = [
            "storm active", "storm check", "storm status",
            "storm daily", "storm ping", "storm online"
        ]
    
    initial_config = read_config()
    try:
        sent_count = int(initial_config.get("spam_sent_count", "0") or 0)
    except ValueError:
        sent_count = 0
        
    print(f"\033[95m[{PROJECT_NAME}] [SPAWNER] Spammer Thread Initialized at sent_count={sent_count}.\033[0m")
    add_log(f"[{PROJECT_NAME}] [SPAWNER] Thread Online.")

    def _wait(secs):
        if stop_event:
            return stop_event.wait(secs)
        time.sleep(secs)
        return False

    while not (stop_event and stop_event.is_set()):
        try:
            config = read_config()
            spam_enabled = config.get("spam_enabled", "false").lower() == "true"
            spam_chan_raw = config.get("spam_channel_id", "").strip()
            delay_raw = config.get("spam_delay", "15.0")
            try:
                delay = max(1.0, float(delay_raw))
            except ValueError:
                delay = 15.0
                
            custom_msg = config.get("spam_custom_message", "").strip()
            spam_infinity = config.get("spam_infinity", "false").lower() == "true"

            try:
                max_count = int(config.get("spam_count", "0") or 0)
            except ValueError:
                max_count = 0

            if spam_infinity:
                max_count = 0

            if spam_enabled and spam_chan_raw:
                if max_count > 0 and sent_count >= max_count:
                    _wait(5)
                    continue

                target_channels = [c.strip() for c in spam_chan_raw.split(",") if c.strip()]
                if not target_channels:
                    _wait(3)
                    continue

                if custom_msg:
                    custom_list = [m.strip() for m in custom_msg.replace('\n', ',').split(',') if m.strip()]
                    msg_content = random.choice(custom_list) if custom_list else custom_msg
                else:
                    msg_content = random.choice(wordlist)

                for chan_id in target_channels:
                    if stop_event and stop_event.is_set():
                        break
                    try:
                        sent_ok = False
                        abort_rest = False
                        if bot is not None:
                            try:
                                resp = bot.sendMessage(chan_id, msg_content)
                                st = getattr(resp, "status_code", None)
                                if st in (401, 403):
                                    abort_rest = True
                                elif st is None or st in (200, 201):
                                    sent_ok = True
                            except Exception:
                                sent_ok = False
                        if not sent_ok and not abort_rest:
                            sent_ok = bool(send_text_to_discord(token, chan_id, msg_content))

                        if sent_ok:
                            sent_count += 1
                            try:
                                write_config({"spam_sent_count": str(sent_count)})
                            except Exception:
                                pass
                            limit_str = "INF" if (spam_infinity or max_count == 0) else f"{max_count}"
                            log_msg = f"[{PROJECT_NAME}] [SPAWNER] Sent msg #{sent_count} ({limit_str}): {msg_content[:35]}"
                            print(f"\033[95m{log_msg}\033[0m")
                            add_log(log_msg)
                        else:
                            print(f"\033[91m[{PROJECT_NAME}] [SPAWNER] Failed sending to channel {chan_id}\033[0m")
                    except Exception as send_err:
                        print(f"\033[91m[{PROJECT_NAME}] [SPAWNER] Dispatch error to channel {chan_id}: {send_err}\033[0m")
                
                _wait(delay)
            else:
                _wait(3)
        except Exception as loop_err:
            print(f"\033[91m[{PROJECT_NAME}] [SPAWNER] Cycle exception: {loop_err}\033[0m")
            _wait(5)

def setup(bot, token=None, stop_event=None):
    import threading
    print(f"\033[96m[{PROJECT_NAME}] SPAWNER MODULE ARMED & SYNCED WITH CONFIG.TXT.\033[0m")
    threading.Thread(target=run_spammer, args=(bot, token, stop_event), daemon=True).start()
