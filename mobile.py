import base64
import datetime
import io
import json
import os
import time
import requests
from google import genai
from google.genai import types
from gtts import gTTS
import streamlit as st
import streamlit.components.v1 as components

# 구글 캘린더 모듈
try:
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    CALENDAR_AVAILABLE = True
except ImportError:
    CALENDAR_AVAILABLE = False

# ==========================================
# 🕒 한국 시간대(KST) 및 기본 헬퍼
# ==========================================
KST = datetime.timezone(datetime.timedelta(hours=9))

def get_kst_now():
    return datetime.datetime.now(KST)

st.set_page_config(
    page_title="Ambient Core",
    page_icon="🌌",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ==========================================
# 🔑 API 키 및 캘린더 ID 로드
# ==========================================
try:
    if "GEMINI_KEY" in st.secrets:
        GEMINI_API_KEY = st.secrets["GEMINI_KEY"]
        TARGET_CALENDAR_ID = st.secrets.get("CALENDAR_ID", "primary")
    else:
        import config
        GEMINI_API_KEY = config.GEMINI_KEY
        TARGET_CALENDAR_ID = config.CALENDAR_ID
except Exception:
    GEMINI_API_KEY = ""
    TARGET_CALENDAR_ID = "primary"

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# 세션 초기화
defaults = {
    "is_speaking": False,
    "is_processing": False,
    "speech_text": "",
    "audio_b64": "",
    "daily_logs": [],
    "todo_items": [],  # 📋 할 일 / 메모할 것들 전용 보관함
    "calendar_events": [],
    "cal_debug_err": "연결 준비 완료",
    "last_processed_payload": "",
    "speaking_finished_time": 0.0,
    "vibrate_pattern": "",
    "voice_debug_log": "음성 대기 중",
    "timer_target_epoch": 0,
    "alarm_badge_str": "",
    "stop_alarm_trigger": False,
    "reminded_event_ids": set(),
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

@st.cache_data(ttl=1800, show_spinner=False)
def get_live_weather(lat=37.5665, lon=126.9780):
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            f"&current=temperature_2m,precipitation"
            f"&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            f"&timezone=Asia%2FSeoul"
        )
        res = requests.get(url, timeout=1.5).json()
        current_temp = res.get("current", {}).get("temperature_2m", 20.0)
        daily = res.get("daily", {})
        t_max = daily.get("temperature_2m_max", [current_temp])[0]
        t_min = daily.get("temperature_2m_min", [current_temp])[0]
        rain_prob = daily.get("precipitation_probability_max", [0])[0]
        desc = f"현재 {current_temp}°C (최저 {t_min}°C / 최고 {t_max}°C)"
        desc += f", 비 예보({rain_prob}%)" if rain_prob >= 40 else f", 맑음({rain_prob}%)"
        return desc, rain_prob
    except Exception:
        return "현재 약 20°C, 온화하고 맑은 날씨", 0

SERVICE_ACCOUNT_FILE = 'service_account.json'
SCOPES = ['https://www.googleapis.com/auth/calendar']

# ==========================================
# 📅 캘린더 연동 함수
# ==========================================
@st.cache_resource(show_spinner=False)
def get_cached_calendar_service():
    if not CALENDAR_AVAILABLE:
        return None
    try:
        if "gcp_service_account" in st.secrets:
            creds_dict = dict(st.secrets["gcp_service_account"])
            if "private_key" in creds_dict:
                creds_dict["private_key"] = creds_dict["private_key"].replace("\\n", "\n")
            creds = service_account.Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
        elif os.path.exists(SERVICE_ACCOUNT_FILE):
            creds = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=SCOPES)
        else:
            return None
        return build('calendar', 'v3', credentials=creds, cache_discovery=False)
    except Exception:
        return None

def get_calendar_events_raw(days_ahead: int = 7):
    service = get_cached_calendar_service()
    if not service:
        return []
    try:
        start_dt = get_kst_now().isoformat()
        end_dt = (get_kst_now() + datetime.timedelta(days=days_ahead)).isoformat()
        events_result = service.events().list(
            calendarId=TARGET_CALENDAR_ID,
            timeMin=start_dt,
            timeMax=end_dt,
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        return events_result.get('items', [])
    except Exception:
        return []

def get_calendar_events_for_date(target_date: datetime.date):
    service = get_cached_calendar_service()
    if not service:
        return [f"{ev['time']} : {ev['title']}" for ev in st.session_state.calendar_events]
    
    try:
        start_dt = datetime.datetime.combine(target_date, datetime.time.min, tzinfo=KST).isoformat()
        end_dt = datetime.datetime.combine(target_date, datetime.time.max, tzinfo=KST).isoformat()

        events_result = service.events().list(
            calendarId=TARGET_CALENDAR_ID,
            timeMin=start_dt,
            timeMax=end_dt,
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        
        items = events_result.get('items', [])
        formatted = []
        for item in items:
            summary = item.get('summary', '제목 없는 일정')
            start = item.get('start', {}).get('dateTime', item.get('start', {}).get('date', ''))
            item_id = item.get('id', '')
            if "T" in start:
                t_str = start.split("T")[1][:5]
                formatted.append({"id": item_id, "text": f"{t_str} {summary}", "start_dt_str": start, "title": summary})
            else:
                formatted.append({"id": item_id, "text": f"종일: {summary}", "start_dt_str": "", "title": summary})
        return formatted
    except Exception:
        return []

def add_event_to_google_calendar(summary: str, start_dt: datetime.datetime, duration_hours: int = 1):
    service = get_cached_calendar_service()
    if not service:
        return False, "캘린더 인증 서비스 없음"
    try:
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=KST)
        end_dt = start_dt + datetime.timedelta(hours=duration_hours)

        event = {
            'summary': summary,
            'description': '앰비언트 비서 음성 대화 자동 포착 일정',
            'start': {'dateTime': start_dt.isoformat(), 'timeZone': 'Asia/Seoul'},
            'end': {'dateTime': end_dt.isoformat(), 'timeZone': 'Asia/Seoul'},
        }
        service.events().insert(calendarId=TARGET_CALENDAR_ID, body=event).execute()
        st.session_state["cal_debug_err"] = "캘린더 등록 성공"
        return True, "성공"
    except Exception as e:
        err_msg = str(e)
        st.session_state["cal_debug_err"] = f"등록 실패: {err_msg}"
        return False, err_msg

def delete_event_from_google_calendar(event_id: str):
    service = get_cached_calendar_service()
    if not service:
        return False
    try:
        service.events().delete(calendarId=TARGET_CALENDAR_ID, eventId=event_id).execute()
        return True
    except Exception:
        return False

# 🕒 10분 전 일정 사전 햅틱 리마인더 체커
def check_upcoming_event_reminder(events_list):
    now = get_kst_now()
    for ev in events_list:
        if not isinstance(ev, dict) or not ev.get("start_dt_str"):
            continue
        ev_id = ev.get("id")
        if ev_id in st.session_state.reminded_event_ids:
            continue
        try:
            start_iso = ev.get("start_dt_str")
            ev_start = datetime.datetime.fromisoformat(start_iso)
            diff_sec = (ev_start - now).total_seconds()
            if 0 <= diff_sec <= 600:
                st.session_state.reminded_event_ids.add(ev_id)
                st.session_state.vibrate_pattern = "[250, 120, 250]"
                now_tag = now.strftime("%H:%M")
                st.session_state.daily_logs.append(f"[{now_tag}] 🔔 일정 10분 전 알림: {ev.get('title')}")
                break
        except Exception:
            pass

# ==========================================
# 🤖 Gemini API 호출
# ==========================================
def call_gemini(prompt: str) -> dict:
    if not client:
        return None
    
    active_models = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"]
    
    for model_name in active_models:
        for attempt in range(2):
            try:
                res = client.models.generate_content(
                    model=model_name,
                    contents=[prompt],
                    config={
                        "response_mime_type": "application/json",
                    }
                )
                return json.loads(res.text)
            except Exception as e:
                err_msg = str(e)
                if "503" in err_msg or "UNAVAILABLE" in err_msg:
                    time.sleep(0.3)
                    continue
                break
                
    st.session_state["voice_debug_log"] = "Gemini 모델 응답 실패"
    return None

def create_audio_b64(text: str) -> str:
    fp = io.BytesIO()
    tts = gTTS(text=text, lang="ko")
    tts.write_to_fp(fp)
    fp.seek(0)
    return base64.b64encode(fp.read()).decode()

def trigger_morning_briefing(wake_up_prefix: bool = False):
    today = get_kst_now().date()
    today_events = get_calendar_events_for_date(today)
    event_titles = [ev["text"] if isinstance(ev, dict) else ev for ev in today_events]
    fallback_cal = f"오늘 예정된 일정으로는 {', '.join(event_titles)}가 있습니다." if event_titles else "오늘 예정된 특별한 일정은 없습니다."
    weather_desc, rain_prob = get_live_weather()
    
    umbrella_instruction = ""
    if rain_prob >= 40:
        umbrella_instruction = "강수 확률이 높으므로, 브리핑 말미에 '외출 시 우산 꼭 챙기세요'라는 다정한 우산 권유를 반드시 포함하세요."

    prefix_guide = "알람을 끄고 일어난 사용자에게 '좋은 아침입니다, 개운하게 일어나셨나요?' 같은 친근한 아침 기상 멘트로 시작하세요." if wake_up_prefix else "정중하고 활기찬 한국어 2~3문장으로 모닝 브리핑을 작성하세요."

    prompt = f"""
    현재 날씨: {weather_desc}
    오늘 일정: {fallback_cal}
    지침:
    1. {prefix_guide}
    2. {umbrella_instruction}
    JSON: {{"speech": "..."}}
    """
    res = call_gemini(prompt)
    fallback_prefix = "좋은 아침입니다! " if wake_up_prefix else "좋은 아침입니다. "
    fallback_umbrella = " 비 예보가 있으니 우산 꼭 챙기세요!" if rain_prob >= 40 else ""
    speech = res.get("speech") if (res and res.get("speech")) else f"{fallback_prefix}{weather_desc}. {fallback_cal}{fallback_umbrella} 오늘도 힘찬 하루 보내세요."
    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

def trigger_evening_recap():
    tomorrow = get_kst_now().date() + datetime.timedelta(days=1)
    tomorrow_events = get_calendar_events_for_date(tomorrow)
    event_titles = [ev["text"] if isinstance(ev, dict) else ev for ev in tomorrow_events]
    fallback_cal = f"내일 예정된 주요 일정은 {', '.join(event_titles)}입니다." if tomorrow_events else "내일 예정된 특별한 일정은 없습니다."
    
    prompt = f"""
    내일 일정: {fallback_cal}
    요청사항:
    1. 오늘 하루 노고를 격려하세요.
    2. 내일 일정을 안내하세요.
    3. 따뜻한 마무리 인사로 끝맺으세요.
    4. 총 2~3문장 이내 한국어로 작성하세요.
    JSON: {{"speech": "..."}}
    """
    res = call_gemini(prompt)
    speech = res.get("speech") if (res and res.get("speech")) else f"오늘 하루도 정말 고생 많으셨습니다. {fallback_cal} 내일을 위해 푹 쉬시고 좋은 밤 되세요."
    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

# 💡 최근 메모/생각 음성 확인 (To-Do 목록 기준)
def trigger_read_recent_memos():
    todos = st.session_state.todo_items
    if not todos:
        speech = "현재 기록된 할 일이나 메모할 항목이 없습니다."
    else:
        recent = todos[-3:]
        memo_str = ", ".join([t['content'] for t in recent])
        prompt = f"""
        사용자의 최근 할 일/메모 목록: {memo_str}
        위 항목들을 바탕으로 '남겨두신 메모할 항목은 다음과 같습니다...' 형태로 자연스럽고 간결한 1~2문장의 음성 안내를 작성하세요.
        JSON: {{"speech": "..."}}
        """
        res = call_gemini(prompt)
        speech = res.get("speech") if (res and res.get("speech")) else f"남겨두신 메모할 항목은 {memo_str} 입니다."
        
    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

def process_user_speech(user_text: str):
    cleaned = user_text.strip()
    if len(cleaned) < 2:
        return
    st.session_state["voice_debug_log"] = f"입력: '{cleaned}'"

    # ⚡ 1. 로컬 패스트 트랙: 알람 끄기
    if any(k in cleaned for k in ["알람 꺼", "알람꺼", "알람 멈춰", "타이머 꺼", "타이머 취소", "알람 중지", "스톱", "그만", "꺼줘"]):
        was_alarm = bool(st.session_state.alarm_badge_str)
        st.session_state.stop_alarm_trigger = True
        st.session_state.timer_target_epoch = 0
        st.session_state.alarm_badge_str = ""
        st.session_state["voice_debug_log"] += " -> 알람/타이머 해제"
        if was_alarm:
            trigger_morning_briefing(wake_up_prefix=True)
        st.rerun()
        return

    # ⚡ 2. 로컬 패스트 트랙: 최근 메모 확인
    if any(k in cleaned for k in ["메모 알려줘", "메모 확인", "생각 확인", "아까 뭐라고 메모", "메모 뭐 있어", "생각 뭐 있어", "메모 읽어줘", "할일 확인", "할 일 확인"]):
        trigger_read_recent_memos()
        st.rerun()
        return

    # ⚡ 3. 로컬 패스트 트랙: 브리핑 / 리캡
    if any(k in cleaned for k in ["모닝 브리핑", "오늘 일정", "오늘일정", "아침 브리핑", "날씨 알려줘", "일정 브리핑", "오늘 뭐 있어"]):
        trigger_morning_briefing()
        st.rerun()
        return

    if any(k in cleaned for k in ["데일리 리캡", "내일 일정", "내일일정", "저녁 리캡", "하루 정리", "내일 뭐 있어", "리캡"]):
        trigger_evening_recap()
        st.rerun()
        return

    # ⚡ 4. 초고속 로컬 패스트 트랙: 명확한 메모 종결형 (~하기, ~할 것, ~사기, ~가기 등)
    fast_memo_suffixes = ("하기", "할 것", "사기", "보내기", "확인하기", "챙기기", "보기", "내기", "먹기", "가기")
    if cleaned.endswith(fast_memo_suffixes) and not any(kw in cleaned for kw in ["취소", "삭제", "타이머", "알람"]):
        now_tag = get_kst_now().strftime("%H:%M")
        # To-Do 전용 보관함과 일상 로그 모두에 기록
        st.session_state.todo_items.append({"content": cleaned, "time": now_tag})
        st.session_state.daily_logs.append(f"[{now_tag}] 📋 메모 추가: {cleaned}")
        st.session_state.vibrate_pattern = "[80]"
        st.session_state["voice_debug_log"] += f" -> [초고속] To-Do 저장: '{cleaned}'"
        st.rerun()
        return

    # 5. 일정 취소/삭제 명령
    delete_keywords = ["취소", "삭제", "없애", "지워", "빼줘"]
    if any(k in cleaned for k in delete_keywords) and not any(t in cleaned for t in ["타이머", "알람", "메모"]):
        raw_events = get_calendar_events_raw(days_ahead=7)
        if raw_events:
            events_candidates = [
                {"id": ev.get("id"), "summary": ev.get("summary", ""), "start": ev.get("start", {})}
                for ev in raw_events
            ]
            del_prompt = f"""
            일정 취소/삭제 요청: "{cleaned}"
            목록: {json.dumps(events_candidates, ensure_ascii=False)}
            일치하는 일정 id와 summary 반환:
            JSON: {{"id": "이벤트ID 또는 null", "summary": "일정 이름"}}
            """
            del_res = call_gemini(del_prompt)
            if del_res and del_res.get("id"):
                del_id = del_res.get("id")
                del_title = del_res.get("summary", "일정")
                if delete_event_from_google_calendar(del_id):
                    now_tag = get_kst_now().strftime("%H:%M")
                    st.session_state.daily_logs.append(f"[{now_tag}] 🗑️ 캘린더 일정 취소: {del_title}")
                    st.session_state.vibrate_pattern = "[200, 100, 200]"
                    st.session_state["voice_debug_log"] += f" -> '{del_title}' 삭제 완료"
                    st.rerun()
                    return

    # 6. 자연스러운 메모 / 타이머 / 알람 / 캘린더 AI 정밀 분류
    now_dt = get_kst_now()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

    prompt = f"""
    현재 한국 시각: {now_str} (연도: {now_dt.year})
    음성 입력: "{cleaned}"

    지침:
    1. [메모/생각/할일]: '~해야지', '~해야겠다', '~사야 돼', '~챙겨야지', '~잊지 말기', '~가야지', '다이소 가기' 같은 개인적인 할 일/다짐/혼잣말 표현이거나 '메모', '생각', '할일' 포함 시 => type="memo", content에 요약.
    2. [타이머]: '타이머' 또는 'X분/초 뒤' 요청이면 type="timer", seconds에 대기 초.
    3. [알람]: '알람' 또는 'X시에 깨워줘' 요청이면 type="alarm", seconds에 남은 초, time_str="07:00".
    4. [캘린더]: 시간/날짜 명시된 공식 미팅, 회의, 약속, 병원 예약만 type="calendar".
    5. 잡담은 type="ignore".

    JSON 형식:
    {{
        "type": "memo"|"timer"|"alarm"|"calendar"|"ignore",
        "title": "라벨",
        "content": "메모 내용",
        "seconds": 0,
        "time_str": "시간 표기 (예: 03:00 또는 07:30)",
        "year": {now_dt.year},
        "month": 1~12,
        "day": 1~31,
        "hour": 0~23,
        "minute": 0~59
    }}
    """
    res = call_gemini(prompt)
    if not res:
        st.session_state["voice_debug_log"] += " -> Gemini 응답 실패"
        return

    req_type = res.get("type")

    # 💡 빠른 메모 / 생각 / 할 일 캡처
    if req_type == "memo":
        memo_content = res.get("content") or res.get("title") or cleaned
        now_tag = now_dt.strftime("%H:%M")
        # To-Do 전용 보관함과 일상 로그 모두에 기록
        st.session_state.todo_items.append({"content": memo_content, "time": now_tag})
        st.session_state.daily_logs.append(f"[{now_tag}] 📋 메모 추가: {memo_content}")
        st.session_state.vibrate_pattern = "[80]"
        st.session_state["voice_debug_log"] += f" -> To-Do 저장 완료: '{memo_content}'"
        st.rerun()
        return

    # ⏳ 타이머 설정
    if req_type == "timer" and res.get("seconds", 0) > 0:
        sec = int(res.get("seconds"))
        st.session_state.timer_target_epoch = time.time() + sec
        time_display = res.get("time_str", f"{sec}초")
        now_tag = now_dt.strftime("%H:%M")
        st.session_state.daily_logs.append(f"[{now_tag}] ⏳ 타이머 설정: {time_display} 카운트다운")
        st.session_state.vibrate_pattern = "[200, 100, 200]"
        st.session_state["voice_debug_log"] += f" -> 타이머 작동 ({sec}초)"
        st.rerun()
        return

    # ⏰ 알람 설정
    if req_type == "alarm" and res.get("seconds", 0) > 0:
        sec = int(res.get("seconds"))
        time_badge = res.get("time_str", "알람")
        st.session_state.timer_target_epoch = time.time() + sec
        st.session_state.alarm_badge_str = time_badge
        now_tag = now_dt.strftime("%H:%M")
        st.session_state.daily_logs.append(f"[{now_tag}] ⏰ 알람 설정: {time_badge}")
        st.session_state.vibrate_pattern = "[200, 100, 200]"
        st.session_state["voice_debug_log"] += f" -> 알람 작동 ({time_badge})"
        st.rerun()
        return

    # 📅 캘린더 등록
    if req_type == "calendar" and res.get("title"):
        title = res.get("title", "회의")
        time_display = res.get("time_str", "지정 시간")
        try:
            year = int(res.get("year", now_dt.year))
            month = int(res.get("month", now_dt.month))
            day = int(res.get("day", now_dt.day))
            hour = int(res.get("hour", (now_dt.hour + 1) % 24))
            minute = int(res.get("minute", 0))
            target_dt = datetime.datetime(year, month, day, hour, minute, 0, tzinfo=KST)
        except Exception:
            target_dt = now_dt + datetime.timedelta(hours=1)

        success, detail = add_event_to_google_calendar(title, target_dt)
        time_tag = now_dt.strftime("%H:%M")

        if success:
            st.session_state.calendar_events.append({"time": time_display, "title": title})
            st.session_state.daily_logs.append(f"[{time_tag}] 📅 캘린더 등록: {title} ({time_display})")
            st.session_state.vibrate_pattern = "[200, 100, 200]"
            st.session_state["voice_debug_log"] += " -> 캘린더 등록 성공"
        else:
            st.session_state.daily_logs.append(f"[{time_tag}] ⚠️ 등록 실패({detail}): {title}")
            st.session_state["voice_debug_log"] += f" -> 실패: {detail}"

        st.rerun()

# ==========================================
# 🌌 UI 스타일링
# ==========================================
st.markdown(
    """
<style>
html, body, [data-testid="stAppViewContainer"], [data-testid="stHeader"], [data-testid="stToolbar"] {
    background-color: #000000 !important;
    color: #FFFFFF !important;
    opacity: 1 !important;
}

div[data-testid="stAppViewBlockContainer"],
div[data-testid="stVerticalBlock"],
div[data-testid="stElementContainer"],
div[data-testid="stAppViewContainer"] section,
.main {
    opacity: 1 !important;
    filter: none !important;
    transition: none !important;
}

div[data-testid="stStatusWidget"],
div[data-testid="stToastContainer"] {
    display: none !important;
}

.block-container {
    max-width: 440px !important;
    margin: 0 auto !important;
    padding-top: 2vh !important;
}
.ambient-container {
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    margin-top: 25px;
}
.ambient-status {
    margin-top: 18px;
    font-size: 0.95rem;
    letter-spacing: 0.14em;
    text-align: center;
    font-weight: 500;
}
.status-idle { color: #fef08a; }
.status-active { color: #f472b6; font-weight: 600; }
.status-busy { color: #c084fc; font-weight: 600; }

.sub-caption {
    font-size: 0.75rem;
    color: #4b5563;
    margin-top: 6px;
    text-align: center;
}
.speech-sub {
    text-align: center;
    color: #e2e8f0;
    font-size: 0.95rem;
    margin-top: 18px;
    min-height: 28px;
    padding: 0 20px;
    line-height: 1.6;
}
[data-testid="stExpander"] { background-color: transparent !important; border: 1px solid #1f2937 !important; border-radius: 12px !important; }
details > summary { color: #9ca3af !important; font-size: 0.75rem !important; justify-content: center !important; }
div[data-testid="stTextInput"] { display: none !important; }
</style>
""",
    unsafe_allow_html=True,
)

is_active_js = "true" if st.session_state.is_speaking else "false"
is_processing_js = "true" if st.session_state.is_processing else "false"
timer_target = st.session_state.timer_target_epoch
alarm_badge = st.session_state.alarm_badge_str

# 🌌 캔버스 직접 터치 + 즉각 무음 오디오 소멸 + Screen Wake Lock API
star_wave_canvas_html = f"""
<div style="display: flex; justify-content: center; align-items: center; width: 100%; height: 240px; position: relative; cursor: pointer;">
    <canvas id="starWaveCanvas" width="240" height="240" style="background: transparent;"></canvas>
</div>

<script>
    let wakeLockSentinel = null;
    async function requestScreenWakeLock() {{
        try {{
            if ('wakeLock' in navigator) {{
                wakeLockSentinel = await navigator.wakeLock.request('screen');
            }}
        }} catch(err) {{}}
    }}
    requestScreenWakeLock();

    document.addEventListener('visibilitychange', async () => {{
        if (wakeLockSentinel !== null && document.visibilityState === 'visible') {{
            await requestScreenWakeLock();
        }}
    }});

    const canvas = document.getElementById('starWaveCanvas');
    const ctx = canvas.getContext('2d');
    let isSpeaking = {is_active_js};
    let isProcessing = {is_processing_js};
    let timerTargetEpoch = {timer_target};
    let alarmBadgeStr = "{alarm_badge}";

    let tapTimeout = null;
    let lastTapTime = 0;

    function sendTapAction(actionText) {{
        const payload = Date.now() + "|||" + actionText;
        const inputField = window.parent.document.querySelector('input[aria-label="hidden_voice_carrier"]');
        if (!inputField) return;

        const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        nativeSetter.call(inputField, payload);
        inputField.dispatchEvent(new Event('input', {{ bubbles: true }}));
        inputField.dispatchEvent(new Event('change', {{ bubbles: true }}));
        inputField.dispatchEvent(new KeyboardEvent('keydown', {{'key': 'Enter', 'bubbles': true}}));
    }}

    canvas.addEventListener('click', function(e) {{
        requestScreenWakeLock();

        if (window.parent && window.parent.activeAlarmInterval) {{
            clearInterval(window.parent.activeAlarmInterval);
            window.parent.activeAlarmInterval = null;
        }}
        if (window.activeAlarmInterval) {{
            clearInterval(window.activeAlarmInterval);
            window.activeAlarmInterval = null;
        }}
        if ('vibrate' in navigator) navigator.vibrate(0);

        const currentTime = new Date().getTime();
        const tapLength = currentTime - lastTapTime;
        clearTimeout(tapTimeout);

        if (tapLength < 350 && tapLength > 0) {{
            if ('vibrate' in navigator) navigator.vibrate(30);
            sendTapAction("모닝 브리핑");
            e.preventDefault();
        }} else {{
            tapTimeout = setTimeout(() => {{
                if ('vibrate' in navigator) navigator.vibrate(30);
                sendTapAction("알람 꺼");
            }}, 350);
        }}
        lastTapTime = currentTime;
    }});

    const numPoints = 85; 
    let currentBaseRadius = 78;
    let angleOffset = 0;

    const particles = [];
    for (let i = 0; i < numPoints; i++) {{
        particles.push({{
            baseAngle: (i / numPoints) * Math.PI * 2,
            size: Math.random() * 2.2 + 0.9,
            freq: Math.random() * 3 + 2,
            phase: Math.random() * Math.PI * 2,
            alpha: Math.random() * 0.5 + 0.5
        }});
    }}

    function draw() {{
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        const cx = canvas.width / 2;
        const cy = canvas.height / 2;

        const targetRadius = isProcessing ? 34 : 78;
        currentBaseRadius += (targetRadius - currentBaseRadius) * 0.08;

        const speed = isProcessing ? 0.055 : (isSpeaking ? 0.045 : 0.012);
        angleOffset += speed;

        ctx.save();
        ctx.translate(cx, cy);
        
        let coreGlow = "rgba(254, 240, 138, 0.25)";
        let glowRadius = 45;
        if (isProcessing) {{
            coreGlow = "rgba(192, 132, 252, 0.65)";
            glowRadius = 32;
        }} else if (isSpeaking) {{
            coreGlow = "rgba(244, 114, 182, 0.55)";
            glowRadius = 55;
        }}
        
        const radGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, glowRadius);
        radGrad.addColorStop(0, coreGlow);
        radGrad.addColorStop(1, "transparent");
        ctx.fillStyle = radGrad;
        ctx.beginPath();
        ctx.arc(0, 0, glowRadius, 0, Math.PI * 2);
        ctx.fill();

        const nowSec = Date.now() / 1000;
        const hasTimer = timerTargetEpoch > nowSec;
        
        if (!hasTimer) {{
            let beamColor = isProcessing ? "rgba(192, 132, 252, 0.95)" : (isSpeaking ? "rgba(244, 114, 182, 0.95)" : "rgba(255, 255, 255, 0.85)");
            let beamLen = isProcessing ? 10 : (isSpeaking ? 22 : 16);
            ctx.strokeStyle = beamColor;
            ctx.lineWidth = isProcessing ? 1.5 : (isSpeaking ? 1.8 : 1.2);
            ctx.beginPath();
            ctx.moveTo(-beamLen, 0); ctx.lineTo(beamLen, 0);
            ctx.moveTo(0, -beamLen); ctx.lineTo(0, beamLen);
            ctx.stroke();

            ctx.fillStyle = "#ffffff";
            ctx.beginPath();
            ctx.arc(0, 0, isSpeaking ? 3.5 : (isProcessing ? 2.0 : 2.5), 0, Math.PI * 2);
            ctx.fill();
        }} else {{
            const remaining = Math.max(0, Math.ceil(timerTargetEpoch - nowSec));
            const m = Math.floor(remaining / 60);
            const s = remaining % 60;
            const timeText = String(m).padStart(2, '0') + ":" + String(s).padStart(2, '0');

            ctx.font = "600 20px -apple-system, BlinkMacSystemFont, sans-serif";
            ctx.fillStyle = "#ffffff";
            ctx.shadowColor = "#fef08a";
            ctx.shadowBlur = 8;
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(timeText, 0, 1);
            ctx.shadowBlur = 0;
        }}

        if (alarmBadgeStr && alarmBadgeStr.length > 0) {{
            ctx.font = "500 11px -apple-system, BlinkMacSystemFont, sans-serif";
            ctx.fillStyle = "rgba(192, 132, 252, 0.9)";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText("⏰ " + alarmBadgeStr, 0, -48);
        }}

        ctx.restore();

        particles.forEach((p) => {{
            const waveAmp = isProcessing ? 4 : (isSpeaking ? 20 : 6);
            const wave = Math.sin(p.baseAngle * 4 + angleOffset * p.freq + p.phase) * waveAmp;
            const secondaryWave = Math.cos(p.baseAngle * 3 - angleOffset * 3) * (isProcessing ? 2 : 3);
            const r = currentBaseRadius + wave + secondaryWave;
            
            const currentAngle = p.baseAngle + (angleOffset * 0.4);
            const x = cx + Math.cos(currentAngle) * r;
            const y = cy + Math.sin(currentAngle) * r;

            ctx.save();
            ctx.beginPath();
            ctx.arc(x, y, isProcessing ? p.size * 0.85 : (isSpeaking ? p.size * 1.35 : p.size), 0, Math.PI * 2);

            if (isProcessing) {{
                ctx.fillStyle = `rgba(192, 132, 252, ${{p.alpha}})`;
                ctx.shadowColor = '#c084fc';
                ctx.shadowBlur = 8;
            }} else if (isSpeaking) {{
                ctx.fillStyle = `rgba(244, 114, 182, ${{p.alpha}})`;
                ctx.shadowColor = '#f43f5e';
                ctx.shadowBlur = 10;
            }} else {{
                ctx.fillStyle = `rgba(254, 243, 199, ${{p.alpha}})`;
                ctx.shadowColor = '#fef08a';
                ctx.shadowBlur = 4;
            }}

            ctx.fill();
            ctx.restore();
        }});

        requestAnimationFrame(draw);
    }}

    draw();
</script>
"""

if st.session_state.is_speaking:
    status_text = "개입 안내 전달 중"
    status_class = "ambient-status status-active"
elif st.session_state.is_processing:
    status_text = "음성 분석 및 동기화 중"
    status_class = "ambient-status status-busy"
else:
    status_text = "상시 자율 경청 중"
    status_class = "ambient-status status-idle"

st.markdown('<div class="ambient-container">', unsafe_allow_html=True)
components.html(star_wave_canvas_html, height=240)
st.markdown(
    f'<div class="{status_class}">{status_text}</div>'
    f'<div class="sub-caption">Autonomous Ambient Core</div>'
    f'</div>',
    unsafe_allow_html=True
)

# 🔔 가변 햅틱 진동 피드백
if st.session_state.vibrate_pattern:
    components.html(f"<script>if ('vibrate' in navigator) navigator.vibrate({st.session_state.vibrate_pattern});</script>", height=0, width=0)
    st.session_state.vibrate_pattern = ""

# ==========================================
# ⏰ 웹 오디오 알람/타이머 사운드 엔진
# ==========================================
stop_alarm_js = "true" if st.session_state.stop_alarm_trigger else "false"
target_epoch = st.session_state.timer_target_epoch

alarm_timer_js = f"""
<script>
    if (!window.parent.ambientAudioCtx) {{
        window.parent.ambientAudioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }}

    function playChimeBeep() {{
        try {{
            const ctx = window.parent.ambientAudioCtx;
            if (ctx.state === 'suspended') ctx.resume();

            const notes = [523.25, 659.25, 783.99, 1046.50];
            notes.forEach((freq, i) => {{
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.type = 'sine';
                osc.frequency.setValueAtTime(freq, ctx.currentTime + i * 0.16);
                gain.gain.setValueAtTime(0.3, ctx.currentTime + i * 0.16);
                gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.16 + 0.4);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(ctx.currentTime + i * 0.16);
                osc.stop(ctx.currentTime + i * 0.16 + 0.45);
            }});

            if ('vibrate' in navigator) {{
                navigator.vibrate([400, 200, 400, 200, 600]);
            }}
        }} catch(e) {{}}
    }}

    if ({stop_alarm_js}) {{
        if (window.parent.activeAlarmInterval) {{
            clearInterval(window.parent.activeAlarmInterval);
            window.parent.activeAlarmInterval = null;
        }}
    }}

    const targetSec = {target_epoch};
    if (targetSec > 0) {{
        const delayMs = Math.max(0, (targetSec * 1000) - Date.now());
        setTimeout(() => {{
            playChimeBeep();
            window.parent.activeAlarmInterval = setInterval(playChimeBeep, 2500);
            setTimeout(() => {{
                if (window.parent.activeAlarmInterval) {{
                    clearInterval(window.parent.activeAlarmInterval);
                    window.parent.activeAlarmInterval = null;
                }}
            }}, 30000);
        }}, delayMs);
    }}
</script>
"""
components.html(alarm_timer_js, height=0, width=0)

if st.session_state.stop_alarm_trigger:
    st.session_state.stop_alarm_trigger = False

# ==========================================
# 🔊 오디오 플레이어
# ==========================================
if st.session_state.is_speaking and st.session_state.audio_b64:
    st.markdown(f'<div class="speech-sub">🗣️ "{st.session_state.speech_text}"</div>', unsafe_allow_html=True)
    
    audio_player_js = f"""
    <script>
        const audioSrc = "data:audio/mp3;base64,{st.session_state.audio_b64}";
        const audio = new Audio(audioSrc);
        audio.play().catch(function(e) {{
            audio.muted = false;
            audio.play();
        }});
    </script>
    """
    components.html(audio_player_js, height=0, width=0)
    
    text_len = len(st.session_state.speech_text)
    safe_duration = max(2.5, (text_len * 0.22) + 1.2)
    time.sleep(safe_duration)
    
    st.session_state.is_speaking = False
    st.session_state.speech_text = ""
    st.session_state.audio_b64 = ""
    st.session_state.speaking_finished_time = time.time()
    st.rerun()

# ==========================================
# 🎙️ 상시 청취 엔진
# ==========================================
is_speaking_js = "true" if st.session_state.is_speaking else "false"
continuous_headless_voice_js = f"""
<script>
    let recognition = null;
    let speechBuffer = "";
    let speechTimer = null;
    const isSpeaking = {is_speaking_js};

    function sendPayloadToStreamlit(text) {{
        const payload = Date.now() + "|||" + text;
        const inputField = window.parent.document.querySelector('input[aria-label="hidden_voice_carrier"]');
        if (!inputField) return;

        const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        nativeSetter.call(inputField, payload);
        inputField.dispatchEvent(new Event('input', {{ bubbles: true }}));
        inputField.dispatchEvent(new Event('change', {{ bubbles: true }}));
        inputField.dispatchEvent(new KeyboardEvent('keydown', {{'key': 'Enter', 'bubbles': true}}));
    }}

    function startListening() {{
        if (isSpeaking) return;
        if ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window) {{
            const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
            recognition = new SpeechRecognition();
            recognition.lang = 'ko-KR';
            recognition.continuous = true;
            recognition.interimResults = true;

            recognition.onresult = function(event) {{
                let currentSpeech = "";
                for (let i = event.resultIndex; i < event.results.length; ++i) {{
                    if (event.results[i].isFinal) {{
                        speechBuffer += " " + event.results[i][0].transcript.trim();
                    }} else {{
                        currentSpeech += event.results[i][0].transcript;
                    }}
                }}

                clearTimeout(speechTimer);
                speechTimer = setTimeout(() => {{
                    const finalSentence = (speechBuffer + " " + currentSpeech).trim();
                    if (finalSentence.length >= 2) {{
                        sendPayloadToStreamlit(finalSentence);
                    }}
                    speechBuffer = "";
                }}, 380);
            }};

            recognition.onend = function() {{
                if (!isSpeaking) {{
                    try {{ recognition.start(); }} catch(e) {{}}
                }}
            }};
            try {{ recognition.start(); }} catch(e) {{}}
        }}
    }}
    setTimeout(startListening, 300);
</script>
"""
components.html(continuous_headless_voice_js, height=0, width=0)

hidden_voice_data = st.text_input("hidden_voice_carrier", key="hidden_voice_carrier", label_visibility="collapsed")
if hidden_voice_data and not st.session_state.is_speaking:
    if hidden_voice_data != st.session_state.last_processed_payload:
        st.session_state.last_processed_payload = hidden_voice_data
        real_text = hidden_voice_data.split("|||", 1)[1] if "|||" in hidden_voice_data else hidden_voice_data
        if (time.time() - st.session_state.speaking_finished_time) > 1.2:
            st.session_state.is_processing = True
            process_user_speech(real_text)
            st.session_state.is_processing = False

# ==========================================
# ⚙️ 서랍 모니터링 패널
# ==========================================
st.write("<div style='height: 20px;'></div>", unsafe_allow_html=True)
with st.expander("⚙️ Controls & Sync Panel", expanded=False):
    st.write(f"연동 계정: `{TARGET_CALENDAR_ID}`")
    
    st.markdown("**🎙️ 음성 인식 진단 상태**")
    st.code(st.session_state.get("voice_debug_log", "기록 없음"), language="text")

    # 📋 [새로 추가] 메모할 것들 / 할 일 전용 모아보기 보드
    st.markdown("**📋 메모할 것들 (To-Do List)**")
    if st.session_state.todo_items:
        for item in reversed(st.session_state.todo_items):
            st.markdown(f"- `[ ]` **{item['content']}** <span style='color: #6b7280; font-size: 0.8rem;'>({item['time']})</span>", unsafe_allow_html=True)
    else:
        st.caption("기록된 할 일이나 메모가 없습니다. ('다이소 가기', '건전지 사기' 등)")

    st.markdown("**📅 구글 캘린더 실시간 일정 현황**")
    kst_today = get_kst_now().date()
    today_live_events = get_calendar_events_for_date(kst_today)
    
    check_upcoming_event_reminder(today_live_events)
    
    if "cal_debug_err" in st.session_state:
        st.caption(f"연결 상태: `{st.session_state['cal_debug_err']}`")
        
    if today_live_events:
        for ev in today_live_events:
            ev_text = ev["text"] if isinstance(ev, dict) else ev
            st.write(f"- `{ev_text}`")
    else:
        st.caption(f"오늘({kst_today.strftime('%m/%d')}) 등록된 캘린더 일정이 없습니다.")
    
    st.markdown("**📝 전체 일상 로그 기록**")
    if st.session_state.daily_logs:
        for log in reversed(st.session_state.daily_logs):
            st.write(f"- {log}")
    else:
        st.caption("기록된 로그가 아직 없습니다.")