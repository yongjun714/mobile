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

# 캘린더 모듈
try:
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    CALENDAR_AVAILABLE = True
except ImportError:
    CALENDAR_AVAILABLE = False

# ==========================================
# 🕒 한국 시간대(KST) 및 전역 헬퍼
# ==========================================
KST = datetime.timezone(datetime.timedelta(hours=9))

def get_kst_now():
    return datetime.datetime.now(KST)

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

st.set_page_config(
    page_title="Ambient Core",
    page_icon="🌌",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# 세션 초기화
defaults = {
    "is_speaking": False,
    "speech_text": "",
    "audio_b64": "",
    "silent_alert": "",
    "app_mode": "일상 라이프 케어",
    "mode_manual_override": False,
    "daily_logs": [],
    "calendar_events": [],
    "cal_debug_err": "초기화 대기 중",
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

def evaluate_auto_mode():
    if st.session_state.mode_manual_override:
        return st.session_state.app_mode
    now = get_kst_now()
    if now.weekday() < 5 and (9 <= now.hour < 18):
        return "딥워크 몰입 모드"
    return "일상 라이프 케어"

if not st.session_state.mode_manual_override:
    st.session_state.app_mode = evaluate_auto_mode()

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
        res = requests.get(url, timeout=2.5).json()
        current_temp = res.get("current", {}).get("temperature_2m", 20.0)
        daily = res.get("daily", {})
        t_max = daily.get("temperature_2m_max", [current_temp])[0]
        t_min = daily.get("temperature_2m_min", [current_temp])[0]
        rain_prob = daily.get("precipitation_probability_max", [0])[0]
        desc = f"현재 {current_temp}°C (최저 {t_min}°C / 최고 {t_max}°C)"
        desc += f", 비 예보({rain_prob}%)" if rain_prob >= 40 else f", 맑음({rain_prob}%)"
        return desc
    except Exception:
        return "현재 약 20°C, 온화하고 맑은 날씨"

SERVICE_ACCOUNT_FILE = 'service_account.json'
SCOPES = ['https://www.googleapis.com/auth/calendar']

# ==========================================
# 📅 캘린더 서비스 인증 및 KST 조회
# ==========================================
@st.cache_resource(show_spinner=False)
def get_cached_calendar_service():
    if not CALENDAR_AVAILABLE:
        st.session_state["cal_debug_err"] = "googleapiclient 모듈 미설치"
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
            st.session_state["cal_debug_err"] = "Secrets의 [gcp_service_account]를 찾을 수 없음"
            return None
        return build('calendar', 'v3', credentials=creds, cache_discovery=False)
    except Exception as e:
        err_msg = str(e)
        st.session_state["cal_debug_err"] = f"인증 실패: {err_msg}"
        return None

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
            if "T" in start:
                t_str = start.split("T")[1][:5]
                formatted.append(f"{t_str} {summary}")
            else:
                formatted.append(f"종일: {summary}")
        
        st.session_state["cal_debug_err"] = f"정상 연결됨 (조회 일정: {len(formatted)}건)"
        return formatted
    except Exception as e:
        err_msg = str(e)
        st.session_state["cal_debug_err"] = f"API 오류: {err_msg}"
        return []

def add_event_to_google_calendar(summary: str, iso_start_time: str, duration_hours: int = 1):
    service = get_cached_calendar_service()
    if not service:
        return False
    try:
        start_dt = datetime.datetime.fromisoformat(iso_start_time)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=KST)
        end_dt = start_dt + datetime.timedelta(hours=duration_hours)
        event = {
            'summary': summary,
            'description': '앰비언트 비서 음성 대화 자동 포착 일정',
            'start': {'dateTime': start_dt.isoformat(), 'timeZone': 'Asia/Seoul'},
            'end': {'dateTime': end_dt.isoformat(), 'timeZone': 'Asia/Seoul'},
            'reminders': {
                'useDefault': False,
                'overrides': [
                    {'method': 'popup', 'minutes': 30},
                    {'method': 'popup', 'minutes': 10},
                ],
            },
        }
        service.events().insert(calendarId=TARGET_CALENDAR_ID, body=event).execute()
        return True
    except Exception as e:
        st.session_state["cal_debug_err"] = f"일정 추가 실패: {str(e)}"
        return False

# ==========================================
# 🌌 CSS 스타일 (깔끔한 다크 레이아웃)
# ==========================================
st.markdown(
    """
<style>
html, body, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
    background-color: #000000 !important;
    color: #FFFFFF !important;
    overflow-x: hidden;
}

.block-container {
    max-width: 440px !important;
    margin: 0 auto !important;
    padding-top: 2vh !important;
    padding-bottom: 2vh !important;
}

.ambient-container {
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    margin-top: 10px;
    position: relative;
}

.ambient-status {
    margin-top: 16px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 0.9rem;
    letter-spacing: 0.14em;
    text-align: center;
    font-weight: 500;
}
.status-idle { color: #fef08a; }
.status-deepwork { color: #60a5fa; }
.status-active { color: #f472b6; font-weight: 600; }

.sub-caption {
    font-size: 0.75rem;
    color: #4b5563;
    margin-top: 4px;
    text-align: center;
}
.speech-sub {
    text-align: center;
    color: #e2e8f0;
    font-size: 0.93rem;
    margin-top: 14px;
    min-height: 24px;
    padding: 0 20px;
    line-height: 1.55;
}
.silent-banner {
    text-align: center;
    color: #f472b6;
    font-size: 0.82rem;
    margin-top: 12px;
}
[data-testid="stExpander"] {
    background-color: transparent !important;
    border: none !important;
}
details > summary {
    color: #4b5563 !important;
    font-size: 0.75rem !important;
    justify-content: center !important;
    list-style: none !important;
}
details > summary::-webkit-details-marker {
    display: none !important;
}
.stButton > button {
    background-color: transparent !important;
    border: 1px solid #1f2937 !important;
    color: #9ca3af !important;
    border-radius: 20px !important;
    font-size: 0.75rem !important;
    width: 100%;
    transition: all 0.2s ease;
}
.stButton > button:hover {
    border-color: #fef08a !important;
    color: #fef08a !important;
}

/* 음성/비전 브릿지 필드를 완전 투명하게 숨김 */
div[data-testid="stTextInput"] {
    position: absolute !important;
    opacity: 0 !important;
    pointer-events: none !important;
    height: 0px !important;
    margin: 0 !important;
    padding: 0 !important;
}
</style>
""",
    unsafe_allow_html=True,
)

# 무인 스냅샷 워커
ambient_worker_js = """
<video id="silentCamVideo" autoplay playsinline style="display:none;"></video>
<canvas id="silentCamCanvas" style="display:none;"></canvas>

<script>
let wakeLock = null;
async function requestWakeLock() {
    try {
        if ('wakeLock' in navigator) wakeLock = await navigator.wakeLock.request('screen');
    } catch (err) {}
}
requestWakeLock();
document.addEventListener('visibilitychange', async () => {
    if (wakeLock !== null && document.visibilityState === 'visible') await requestWakeLock();
});

async function autoCaptureSilentSnapshot() {
    try {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
        const stream = await navigator.mediaDevices.getUserMedia({ 
            video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } } 
        });
        const video = document.getElementById('silentCamVideo');
        video.srcObject = stream;
        
        setTimeout(() => {
            const canvas = document.getElementById('silentCamCanvas');
            canvas.width = video.videoWidth || 640;
            canvas.height = video.videoHeight || 480;
            const ctx = canvas.getContext('2d');
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
            stream.getTracks().forEach(track => track.stop());
            video.srcObject = null;
            
            const b64Data = canvas.toDataURL('image/jpeg', 0.6).split(',')[1];
            const hiddenVisionInput = window.parent.document.querySelector('input[aria-label="hidden_vision_carrier"]');
            if (hiddenVisionInput && b64Data) {
                const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
                nativeSetter.call(hiddenVisionInput, b64Data);
                hiddenVisionInput.dispatchEvent(new Event('input', { bubbles: true }));
                hiddenVisionInput.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }, 400);
    } catch (err) {}
}
</script>
"""
components.html(ambient_worker_js, height=0, width=0)

def create_audio_b64(text: str) -> str:
    fp = io.BytesIO()
    tts = gTTS(text=text, lang="ko")
    tts.write_to_fp(fp)
    fp.seek(0)
    return base64.b64encode(fp.read()).decode()

def call_gemini(prompt: str, image_part=None, system_instruction=None) -> dict:
    if not client:
        return None
    contents = [prompt] if not image_part else [image_part, prompt]
    config = {
        "response_mime_type": "application/json",
        "temperature": 0.3
    }
    if system_instruction:
        config["system_instruction"] = system_instruction

    try:
        res = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=config
        )
        return json.loads(res.text)
    except Exception as e:
        print(f"[Gemini 호출 예외]: {e}")
        return None

# ☀️ 모닝 브리핑
def trigger_morning_briefing():
    today = get_kst_now().date()
    today_events = get_calendar_events_for_date(today)
    
    if today_events:
        cal_str = "\n".join([f"- {ev}" for ev in today_events])
        events_summary = ", ".join(today_events)
        fallback_cal = f"오늘 예정된 일정으로는 {events_summary}가 있습니다."
    else:
        cal_str = "오늘 예정된 일정이 없습니다."
        fallback_cal = "오늘 예정된 특별한 일정은 없습니다."
        
    weather = get_live_weather()
    prompt = f"""
    당신은 자비스와 같은 인공지능 개인 비서입니다.
    현재 날씨: {weather}
    오늘 등록된 구글 캘린더 일정:
    {cal_str}

    요청사항:
    1. 오늘 날씨 정보를 간결하게 안내하세요.
    2. 오늘 등록된 일정({cal_str})의 시간과 내용을 반드시 직접 언급하며 브리핑하세요. 일정이 없다면 일정이 없다고 하세요.
    3. 정중하고 활기찬 한국어 2~3문장으로 작성하세요.
    
    반드시 아래 JSON 형식으로만 응답하세요:
    {{"speech": "안내 멘트 내용"}}
    """
    res = call_gemini(prompt)
    if res and res.get("speech"):
        speech = res.get("speech")
    else:
        speech = f"좋은 아침입니다. {weather}. {fallback_cal} 오늘도 힘찬 하루 보내세요."

    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

# 🌙 데일리 리캡
def trigger_evening_recap():
    tomorrow = get_kst_now().date() + datetime.timedelta(days=1)
    tomorrow_events = get_calendar_events_for_date(tomorrow)
    
    if tomorrow_events:
        cal_str = "\n".join([f"- {ev}" for ev in tomorrow_events])
        events_summary = ", ".join(tomorrow_events)
        fallback_cal = f"내일 예정된 주요 일정은 {events_summary}입니다."
    else:
        cal_str = "내일 예정된 주요 일정이 없습니다."
        fallback_cal = "내일 예정된 특별한 일정은 없습니다."
        
    memo_str = "\n".join(st.session_state.daily_logs[-3:]) or "기록된 특별 메모 없음"
    
    prompt = f"""
    당신은 자비스와 같은 인공지능 개인 비서입니다.
    [오늘 축적된 메모]:
    {memo_str}
    [내일 예정된 구글 캘린더 일정]:
    {cal_str}

    요청사항:
    1. 오늘 하루의 노고를 위로하세요.
    2. 내일 예정된 구글 캘린더 일정({cal_str})을 미리 짚어주어 내일을 편안하게 대비할 수 있도록 안내하세요.
    3. 차분하고 정중한 한국어 2~3문장 이내로 작성하세요.
    
    반드시 아래 JSON 형식으로만 응답하세요:
    {{"speech": "안내 멘트 내용"}}
    """
    res = call_gemini(prompt)
    if res and res.get("speech"):
        speech = res.get("speech")
    else:
        speech = f"오늘 하루도 정말 수고 많으셨습니다. {fallback_cal} 편안한 밤 보내세요."

    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

# 🎙️ 전체 음성 라우터
def process_user_speech(user_text: str):
    cleaned = user_text.strip()
    if len(cleaned) < 2:
        return

    # 1. 모닝 브리핑 음성 명령
    if any(k in cleaned for k in ["모닝 브리핑", "오늘 일정", "아침 브리핑", "날씨 알려줘", "일정 브리핑", "오늘 뭐 있어"]):
        trigger_morning_briefing()
        return

    # 2. 데일리 리캡 음성 명령
    if any(k in cleaned for k in ["데일리 리캡", "내일 일정", "저녁 리캡", "하루 정리", "내일 뭐 있어", "리캡"]):
        trigger_evening_recap()
        return

    # 3. 캘린더 등록 또는 일반 메모 판단
    now_str = get_kst_now().strftime("%Y-%m-%d %H:%M:%S")
    prompt = f"""
    현재 한국 일시: {now_str}
    들려온 음성 대화: "{cleaned}"
    규칙:
    1. 만남, 약속, 회의, 시간 언급이 있으면 type="calendar", title 생성, ISO 8601 계산 (한국 시간대 기준)
    2. 그 외에는 type="memo", title에 요약
    출력 JSON: {{"type": "calendar"|"memo", "title": "...", "time": "...", "start_iso": "..."}}
    """
    res = call_gemini(prompt)
    if not res:
        return

    if res.get("type") == "calendar" and res.get("time"):
        st.session_state.calendar_events.append({"time": res.get("time"), "title": res.get("title")})
        iso_str = res.get("start_iso")
        if iso_str:
            add_event_to_google_calendar(res.get("title"), iso_str)
        confirm_speech = f"네, {res.get('time')} {res.get('title')} 일정을 캘린더에 등록했습니다."
        st.session_state.speech_text = confirm_speech
        st.session_state.audio_b64 = create_audio_b64(confirm_speech)
        st.session_state.is_speaking = True
    else:
        st.session_state.daily_logs.append(f"[{get_kst_now().strftime('%H:%M')}] {res.get('title', cleaned)}")
        st.session_state.silent_alert = "📝 일상 메모가 기록되었습니다."

def analyze_vision_and_speak(image_bytes: bytes):
    image_part = types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg")
    system_inst = "사용자 상태를 보고 detected_mode('딥워크 몰입 모드'|'일상 라이프 케어') 판별 및 1문장 조언(speech). JSON: {\"detected_mode\": \"...\", \"speech\": \"...\"}"
    res = call_gemini("상태 분석", image_part=image_part, system_instruction=system_inst)
    if res:
        new_mode = res.get("detected_mode")
        if new_mode in ["일상 라이프 케어", "딥워크 몰입 모드"] and not st.session_state.mode_manual_override:
            st.session_state.app_mode = new_mode
        speech = res.get("speech")
        if speech:
            st.session_state.speech_text = speech
            st.session_state.audio_b64 = create_audio_b64(speech)
            st.session_state.is_speaking = True

# ==========================================
# 🌌 별빛 오라클 캔버스
# ==========================================
is_active_js = "true" if st.session_state.is_speaking else "false"

star_wave_canvas_html = f"""
<div style="display: flex; justify-content: center; align-items: center; width: 100%; height: 240px; position: relative;">
    <canvas id="starWaveCanvas" width="240" height="240" style="background: transparent;"></canvas>
</div>

<script>
    const canvas = document.getElementById('starWaveCanvas');
    const ctx = canvas.getContext('2d');
    const isSpeaking = {is_active_js};

    const numPoints = 85; 
    const baseRadius = 78;
    let angleOffset = 0;

    const particles = [];
    for (let i = 0; i < numPoints; i++) {{
        particles.push({{
            baseAngle: (i / numPoints) * Math.PI * 2,
            size: Math.random() * 1.8 + 0.8,
            freq: Math.random() * 3 + 2,
            phase: Math.random() * Math.PI * 2,
            alpha: Math.random() * 0.5 + 0.5
        }});
    }}

    function draw() {{
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        const cx = canvas.width / 2;
        const cy = canvas.height / 2;

        angleOffset += isSpeaking ? 0.035 : 0.012;

        ctx.save();
        ctx.translate(cx, cy);
        
        const coreGlow = isSpeaking ? "rgba(244, 114, 182, 0.4)" : "rgba(254, 240, 138, 0.25)";
        const radGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, 45);
        radGrad.addColorStop(0, coreGlow);
        radGrad.addColorStop(1, "transparent");
        ctx.fillStyle = radGrad;
        ctx.beginPath();
        ctx.arc(0, 0, 45, 0, Math.PI * 2);
        ctx.fill();

        const beamColor = isSpeaking ? "rgba(244, 114, 182, 0.8)" : "rgba(255, 255, 255, 0.85)";
        ctx.strokeStyle = beamColor;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(-16, 0); ctx.lineTo(16, 0);
        ctx.moveTo(0, -16); ctx.lineTo(0, 16);
        ctx.stroke();

        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(0, 0, 2.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        particles.forEach((p) => {{
            const wave = Math.sin(p.baseAngle * 4 + angleOffset * p.freq + p.phase) * (isSpeaking ? 14 : 6);
            const secondaryWave = Math.cos(p.baseAngle * 2 - angleOffset * 2) * (isSpeaking ? 6 : 3);
            const r = baseRadius + wave + secondaryWave;
            
            const currentAngle = p.baseAngle + (angleOffset * 0.3);
            const x = cx + Math.cos(currentAngle) * r;
            const y = cy + Math.sin(currentAngle) * r;

            ctx.save();
            ctx.beginPath();
            ctx.arc(x, y, p.size, 0, Math.PI * 2);

            if (isSpeaking) {{
                ctx.fillStyle = `rgba(244, 114, 182, ${{p.alpha}})`;
                ctx.shadowColor = '#e879f9';
                ctx.shadowBlur = 8;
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

# 상태 텍스트
if st.session_state.is_speaking:
    status_text = "개입 안내 전달 중"
    status_class = "ambient-status status-active"
else:
    status_text = f"{st.session_state.app_mode} 자율 관찰 중"
    status_class = "ambient-status status-idle" if st.session_state.app_mode == "일상 라이프 케어" else "ambient-status status-deepwork"

st.markdown('<div class="ambient-container">', unsafe_allow_html=True)
components.html(star_wave_canvas_html, height=240)
st.markdown(
    f'<div class="{status_class}">{status_text}</div>'
    f'<div class="sub-caption">Autonomous Ambient Core</div>'
    f'</div>',
    unsafe_allow_html=True
)

if st.session_state.is_speaking and st.session_state.audio_b64:
    st.markdown(f'<div class="speech-sub">🗣️ "{st.session_state.speech_text}"</div>', unsafe_allow_html=True)
    audio_tag = f'<audio autoplay style="display:none;"><source src="data:audio/mp3;base64,{st.session_state.audio_b64}" type="audio/mp3"></audio>'
    st.markdown(audio_tag, unsafe_allow_html=True)
    
    text_len = len(st.session_state.speech_text)
    safe_duration = max(2.2, (text_len * 0.21) + 1.2)
    time.sleep(safe_duration)
    
    st.session_state.is_speaking = False
    st.session_state.speech_text = ""
    st.session_state.audio_b64 = ""
    st.rerun()

if st.session_state.silent_alert:
    st.markdown(f'<div class="silent-banner">{st.session_state.silent_alert}</div>', unsafe_allow_html=True)
    st.session_state.silent_alert = ""

# ==========================================
# 🎙️ 상시 청취 마이크 (React DOM 완벽 동기화 엔진)
# ==========================================
continuous_voice_js = """
<div style="display: flex; justify-content: center; align-items: center; margin-top: 15px;">
    <button id="micBtn" onclick="toggleContinuousMic()" style="
        background-color: transparent; border: 1px solid rgba(255, 255, 255, 0.2);
        color: #9CA3AF; border-radius: 20px; padding: 6px 20px; font-size: 0.8rem;
        cursor: pointer; display: flex; align-items: center; gap: 6px; font-family: sans-serif;
    ">
        🎙️ 상시 청취 시작
    </button>
</div>
<script>
    let recognition;
    let shouldListen = false;
    let speechBuffer = "";
    let speechTimer = null;
    const btn = document.getElementById("micBtn");

    function sendToStreamlit(value) {
        const inputField = window.parent.document.querySelector('input[aria-label="hidden_voice_carrier"]');
        if (!inputField) return;
        
        // React 16+의 native value setter를 강제 호출하여 Streamlit 백엔드로 즉시 전송
        const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        nativeSetter.call(inputField, value);
        inputField.dispatchEvent(new Event('input', { bubbles: true }));
        inputField.dispatchEvent(new Event('change', { bubbles: true }));
        inputField.dispatchEvent(new KeyboardEvent('keydown', {'key': 'Enter', 'bubbles': true}));
    }

    if ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window) {
        const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
        recognition = new SpeechRecognition();
        recognition.lang = 'ko-KR';
        recognition.continuous = true;
        recognition.interimResults = true;

        recognition.onstart = function() {
            btn.innerHTML = "🟢 경청 중 (주변 감지)";
            btn.style.borderColor = "#fef08a";
            btn.style.color = "#fef08a";
            btn.style.boxShadow = "none";
        };

        recognition.onresult = function(event) {
            let currentSpeech = "";
            for (let i = event.resultIndex; i < event.results.length; ++i) {
                if (event.results[i].isFinal) {
                    speechBuffer += " " + event.results[i][0].transcript.trim();
                } else {
                    currentSpeech += event.results[i][0].transcript;
                }
            }

            btn.innerHTML = "🎧 듣고 있는 중...";
            btn.style.borderColor = "#38BDF8";
            btn.style.color = "#38BDF8";

            clearTimeout(speechTimer);
            speechTimer = setTimeout(() => {
                const finalSentence = (speechBuffer + " " + currentSpeech).trim();
                if (finalSentence.length >= 2) {
                    btn.innerHTML = "⚡ 접수 완료 · 처리 중...";
                    btn.style.boxShadow = "0 0 10px rgba(254, 240, 138, 0.4)";
                    sendToStreamlit(finalSentence);
                }
                speechBuffer = "";
                setTimeout(() => {
                    if (shouldListen) {
                        btn.innerHTML = "🟢 경청 중 (주변 감지)";
                        btn.style.borderColor = "#fef08a";
                        btn.style.color = "#fef08a";
                        btn.style.boxShadow = "none";
                    }
                }, 1000);
            }, 1100);
        };

        recognition.onend = function() {
            if (shouldListen) {
                try { recognition.start(); } catch(e) {}
            } else {
                btn.innerHTML = "🎙️ 상시 청취 시작";
                btn.style.borderColor = "rgba(255, 255, 255, 0.2)";
                btn.style.color = "#9CA3AF";
                btn.style.boxShadow = "none";
            }
        };
    } else {
        btn.innerHTML = "⚠️ 마이크 미지원";
        btn.disabled = true;
    }

    function toggleContinuousMic() {
        if (!recognition) return;
        shouldListen = !shouldListen;
        if (shouldListen) {
            speechBuffer = "";
            try { recognition.start(); } catch(e) {}
        } else {
            clearTimeout(speechTimer);
            speechBuffer = "";
            recognition.stop();
            btn.innerHTML = "🎙️ 상시 청취 시작";
            btn.style.borderColor = "rgba(255, 255, 255, 0.2)";
            btn.style.color = "#9CA3AF";
            btn.style.boxShadow = "none";
        }
    }
</script>
"""
components.html(continuous_voice_js, height=45)

# 음성 수신용 히든 필드
if "last_processed_voice" not in st.session_state:
    st.session_state.last_processed_voice = ""

hidden_voice_data = st.text_input(
    "hidden_voice_carrier",
    key="hidden_voice_carrier",
    label_visibility="collapsed"
)
if hidden_voice_data and not st.session_state.is_speaking:
    if hidden_voice_data != st.session_state.last_processed_voice:
        st.session_state.last_processed_voice = hidden_voice_data
        process_user_speech(hidden_voice_data)
        st.rerun()

if "last_processed_vision" not in st.session_state:
    st.session_state.last_processed_vision = ""

hidden_vision_data = st.text_input(
    "hidden_vision_carrier",
    key="hidden_vision_carrier",
    label_visibility="collapsed"
)
if hidden_vision_data and not st.session_state.is_speaking:
    if hidden_vision_data != st.session_state.last_processed_vision:
        st.session_state.last_processed_vision = hidden_vision_data
        try:
            raw_bytes = base64.b64decode(hidden_vision_data)
            analyze_vision_and_speak(raw_bytes)
        except Exception:
            pass

hidden_vision_data = st.text_input(
    "hidden_vision_carrier",
    key="hidden_vision_carrier",
    label_visibility="collapsed"
)
if hidden_vision_data and not st.session_state.is_speaking:
    try:
        raw_bytes = base64.b64decode(hidden_vision_data)
        st.session_state["hidden_vision_carrier"] = ""
        analyze_vision_and_speak(raw_bytes)
    except Exception:
        pass

# 서랍 제어 패널
st.write("<div style='height: 10px;'></div>", unsafe_allow_html=True)
with st.expander("⚙️ Controls & Sync Panel", expanded=False):
    auto_status = "자동 판별 중" if not st.session_state.mode_manual_override else "수동 고정 모드"
    st.write(f"현재 상태: `{auto_status}` | 대상: `{TARGET_CALENDAR_ID}`")
    
    mode_choice = st.radio(
        "운영 모드",
        ["일상 라이프 케어", "딥워크 몰입 모드"],
        index=0 if st.session_state.app_mode == "일상 라이프 케어" else 1,
        horizontal=True,
        label_visibility="collapsed"
    )
    if mode_choice != st.session_state.app_mode:
        st.session_state.app_mode = mode_choice
        st.session_state.mode_manual_override = True
        st.rerun()

    c1, c2 = st.columns(2)
    with c1:
        if st.button("☀️ 모닝 브리핑"):
            trigger_morning_briefing()
            st.rerun()
    with c2:
        if st.button("🌙 데일리 리캡"):
            trigger_evening_recap()
            st.rerun()

    st.markdown("---")
    st.markdown("**📅 구글 캘린더 실시간 일정 현황**")
    
    kst_today = get_kst_now().date()
    today_live_events = get_calendar_events_for_date(kst_today)
    
    if "cal_debug_err" in st.session_state:
        st.caption(f"연결 상태: `{st.session_state['cal_debug_err']}`")
        
    if today_live_events:
        for ev in today_live_events:
            st.write(f"- `{ev}`")
    else:
        st.caption(f"오늘({kst_today.strftime('%m/%d')}) 등록된 캘린더 일정이 없습니다.")
    
    st.markdown("**📝 축적된 일상 메모**")
    if st.session_state.daily_logs:
        for log in st.session_state.daily_logs:
            st.write(f"- {log}")
    else:
        st.caption("기록된 일상이 아직 없습니다.")