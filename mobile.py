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
# 🔑 API 키 및 캘린더 ID 로드 (로컬 / 클라우드 호환)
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
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

def evaluate_auto_mode():
    if st.session_state.mode_manual_override:
        return st.session_state.app_mode
    now = datetime.datetime.now()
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
# 📅 캘린더 서비스 인증
# ==========================================
@st.cache_resource(show_spinner=False)
def get_cached_calendar_service():
    if not CALENDAR_AVAILABLE:
        return None
    try:
        if "gcp_service_account" in st.secrets:
            creds_dict = dict(st.secrets["gcp_service_account"])
            creds = service_account.Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
        elif os.path.exists(SERVICE_ACCOUNT_FILE):
            creds = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=SCOPES)
        else:
            return None
        return build('calendar', 'v3', credentials=creds, cache_discovery=False)
    except Exception as e:
        print(f"[서비스 계정 오류] {e}")
        return None

def add_event_to_google_calendar(summary: str, iso_start_time: str, duration_hours: int = 1):
    service = get_cached_calendar_service()
    if not service:
        print("[캘린더 실패] 서비스 계정 인증 정보가 유효하지 않습니다.")
        return False
    try:
        start_dt = datetime.datetime.fromisoformat(iso_start_time)
        end_dt = start_dt + datetime.timedelta(hours=duration_hours)
        event = {
            'summary': summary,
            'description': '앰비언트 비서 일상 대화 자동 포착 일정',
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
        res = service.events().insert(calendarId=TARGET_CALENDAR_ID, body=event).execute()
        print(f"[캘린더 등록 성공] 스마트폰 알람 설정 완료: {res.get('htmlLink')}")
        return True
    except Exception as e:
        print(f"\n[캘린더 등록 실패 상세 로그]: {e}\n")
        return False

# ==========================================
# 🌌 CSS: 우주선 뷰포트 은하수 & 반응형 대칭 디자인
# ==========================================
st.markdown(
    """
<style>
html, body, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
    background-color: #000000 !important;
    color: #FFFFFF !important;
    overflow-x: hidden;
}

/* 🖥️ PC & 📱 모바일 반응형 중앙 대칭 컨테이너 */
.block-container {
    max-width: 440px !important;
    margin: 0 auto !important;
    padding-top: 3vh !important;
    padding-bottom: 2vh !important;
}

.ambient-container {
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    height: 46vh;
    position: relative;
}

/* 🛸 우주선 원형 뷰포트 창틀 외벽 */
.orb-stage {
    position: relative;
    width: 220px;
    height: 220px;
    display: flex;
    justify-content: center;
    align-items: center;
    border-radius: 50%;
    padding: 10px;
    background: radial-gradient(circle, #020408 65%, #0f172a 88%, #1e293b 100%);
    box-shadow: 0 0 40px rgba(0, 0, 0, 0.95), inset 0 0 20px rgba(0, 0, 0, 0.9);
    border: 3px solid #1e2433;
}

/* 🪐 리얼 은하수 뷰포트 코어 */
.core-orb {
    width: 190px;
    height: 190px;
    border-radius: 50%;
    position: relative;
    overflow: hidden;
    box-shadow: inset 0 0 30px rgba(0, 0, 0, 0.95), 0 0 25px rgba(254, 240, 138, 0.12);
    border: 2px solid rgba(255, 255, 255, 0.1);
}

/* 창문 너머 천천히 흐르는 은하수 배경 */
.galaxy-bg {
    position: absolute;
    top: -50%;
    left: -50%;
    width: 200%;
    height: 200%;
    background: 
        radial-gradient(1px 1px at 30px 40px, rgba(255, 255, 255, 0.95), transparent),
        radial-gradient(1.5px 1.5px at 110px 70px, rgba(254, 243, 199, 0.95), transparent),
        radial-gradient(1px 1px at 150px 130px, rgba(255, 255, 255, 0.8), transparent),
        radial-gradient(2px 2px at 60px 170px, rgba(254, 240, 138, 0.9), transparent),
        radial-gradient(1.2px 1.2px at 190px 210px, rgba(255, 255, 255, 0.85), transparent),
        radial-gradient(1.8px 1.8px at 230px 100px, rgba(255, 255, 255, 0.95), transparent),
        radial-gradient(1px 1px at 70px 90px, rgba(255, 255, 255, 0.75), transparent),
        radial-gradient(1.5px 1.5px at 140px 180px, rgba(254, 243, 199, 0.85), transparent),
        linear-gradient(45deg, 
            transparent 30%, 
            rgba(180, 125, 80, 0.28) 45%, 
            rgba(254, 243, 199, 0.45) 50%, 
            rgba(110, 135, 175, 0.35) 55%, 
            transparent 70%
        ),
        radial-gradient(circle at 60% 40%, rgba(15, 23, 42, 0.95) 0%, #030712 85%);
    animation: galaxyRotate 90s linear infinite;
}

/* 🌟 중앙의 찬란한 십자 별빛 (Cross Star) */
.star-cross {
    position: absolute;
    top: 50%;
    left: 46%;
    transform: translate(-50%, -50%);
    width: 6px;
    height: 6px;
    background: #ffffff;
    border-radius: 50%;
    box-shadow: 0 0 14px 2px rgba(255, 255, 255, 0.95), 0 0 25px 6px rgba(254, 240, 138, 0.55);
    animation: starTwinkle 3.5s ease-in-out infinite alternate;
}

/* 십자 광원 수평 / 수직 광선 */
.star-cross::before {
    content: '';
    position: absolute;
    top: 2px;
    left: -24px;
    width: 54px;
    height: 2px;
    background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.95), transparent);
}
.star-cross::after {
    content: '';
    position: absolute;
    top: -24px;
    left: 2px;
    width: 2px;
    height: 54px;
    background: linear-gradient(180deg, transparent, rgba(255, 255, 255, 0.95), transparent);
}

@keyframes galaxyRotate {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}

@keyframes starTwinkle {
    0% { transform: translate(-50%, -50%) scale(0.85); opacity: 0.7; filter: drop-shadow(0 0 5px #fff); }
    100% { transform: translate(-50%, -50%) scale(1.2); opacity: 1; filter: drop-shadow(0 0 12px #fef08a); }
}

/* 말할 때 우주선의 오로라 반응 효과 */
.core-active .galaxy-bg {
    filter: hue-rotate(240deg) brightness(1.3);
    transition: filter 0.8s ease;
}
.core-active .star-cross {
    box-shadow: 0 0 16px 3px rgba(232, 121, 249, 1), 0 0 32px 8px rgba(192, 132, 252, 0.8);
}

/* 파동 리플 효과 */
.sound-ripple {
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: 190px;
    height: 190px;
    border-radius: 50%;
    border: 2px solid rgba(232, 121, 249, 0.7);
    z-index: 2;
    pointer-events: none;
    will-change: width, height, opacity;
    animation: ripple-out 2.2s cubic-bezier(0, 0.2, 0.8, 1) infinite;
}
.ripple-2 { animation-delay: 0.7s; }
.ripple-3 { animation-delay: 1.4s; }

@keyframes ripple-out {
    0% { width: 190px; height: 190px; opacity: 0.85; border-color: rgba(232, 121, 249, 0.85); }
    100% { width: 330px; height: 330px; opacity: 0; border-color: rgba(147, 51, 234, 0); }
}

.ambient-status {
    margin-top: 22px;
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
    margin-top: 5px;
    text-align: center;
}
.speech-sub {
    text-align: center;
    color: #e2e8f0;
    font-size: 0.93rem;
    margin-top: 15px;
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

/* 입력창 테두리 정리 */
[data-testid="stTextInputRootElement"],
div[data-baseweb="input"],
div[data-baseweb="base-input"] {
    background-color: transparent !important;
    border: none !important;
    box-shadow: none !important;
    outline: none !important;
}

.stTextInput input {
    background-color: #050505 !important;
    border: 1px solid #262626 !important;
    color: #ffffff !important;
    border-radius: 14px !important;
    font-size: 0.85rem !important;
    text-align: center !important;
    outline: none !important;
    box-shadow: none !important;
    transition: border-color 0.2s ease, box-shadow 0.2s ease !important;
}

.stTextInput input:focus {
    border: 1.5px solid #ef4444 !important;
    box-shadow: 0 0 8px rgba(239, 68, 68, 0.4) !important;
    outline: none !important;
}

/* 숨김 데이터 수신용 입력창 은닉 */
[data-testid="stTextInput"]:has(input[aria-label="hidden_vision_carrier"]) {
    display: none !important;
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
                hiddenVisionInput.value = b64Data;
                hiddenVisionInput.dispatchEvent(new Event('input', { bubbles: true }));
                hiddenVisionInput.dispatchEvent(new KeyboardEvent('keydown', {'key': 'Enter', 'bubbles': true}));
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
        print("[Gemini 미연결] API 키가 설정되지 않았습니다.")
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
        print(f"[Gemini 호출 실패 상세]: {e}")
        return None

def process_user_speech(user_text: str):
    cleaned = user_text.strip()
    if len(cleaned) < 4:
        return
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    prompt = f"""
    현재 일시: {now_str}
    들려온 일상 대화: "{cleaned}"
    규칙:
    1. 만남, 약속, 시간 언급이 있으면 type="calendar", title 생성, ISO 8601 계산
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
        st.session_state.silent_alert = f"🔔 스마트폰 알람 설정됨: {res.get('title')} ({res.get('time')})"
    else:
        st.session_state.daily_logs.append(f"[{datetime.datetime.now().strftime('%H:%M')}] {res.get('title', cleaned)}")
        st.session_state.silent_alert = "📝 일상 메모 기록됨"

def trigger_morning_briefing():
    cal_str = "\n".join([f"- {ev['time']} : {ev['title']}" for ev in st.session_state.calendar_events]) or "오늘 등록된 주요 일정이 없습니다."
    weather = get_live_weather()
    prompt = f"[일정]:\n{cal_str}\n[날씨]: {weather}\n아침 브리핑: 2문장 이내. JSON: {{\"speech\": \"...\"}}"
    res = call_gemini(prompt)
    speech = res.get("speech") if res else f"좋은 아침입니다. {weather}. 오늘 하루도 힘차게 시작해 보세요."
    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

def trigger_evening_recap():
    memo_str = "\n".join(st.session_state.daily_logs) or "특별한 메모 없음"
    cal_str = "\n".join([f"- {ev['time']} : {ev['title']}" for ev in st.session_state.calendar_events]) or "내일 예정된 주요 일정이 없습니다."
    prompt = f"[메모]:\n{memo_str}\n[일정]:\n{cal_str}\n저녁 리캡: 2문장 작성. JSON: {{\"speech\": \"...\"}}"
    res = call_gemini(prompt)
    speech = res.get("speech") if res else "오늘 하루도 수고 많으셨습니다. 편안한 밤 보내세요."
    st.session_state.speech_text = speech
    st.session_state.audio_b64 = create_audio_b64(speech)
    st.session_state.is_speaking = True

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
# 🪐 UI 렌더링부: 우주선 뷰포트 은하수 & 별빛
# ==========================================
active_class = "core-active" if st.session_state.is_speaking else ""
if st.session_state.is_speaking:
    status_text = "개입 안내 전달 중"
    status_class = "ambient-status status-active"
    ripples = '<div class="sound-ripple"></div><div class="sound-ripple ripple-2"></div><div class="sound-ripple ripple-3"></div>'
else:
    status_text = f"{st.session_state.app_mode} 자율 관찰 중"
    status_class = "ambient-status status-idle" if st.session_state.app_mode == "일상 라이프 케어" else "ambient-status status-deepwork"
    ripples = ""

orb_html = f"""
<div class="orb-stage">
    {ripples}
    <div class="core-orb {active_class}">
        <div class="galaxy-bg"></div>
        <div class="star-cross"></div>
    </div>
</div>
"""

st.markdown(
    f'<div class="ambient-container">'
    f'{orb_html}'
    f'<div class="{status_class}">{status_text}</div>'
    f'<div class="sub-caption">Autonomous Ambient Core</div>'
    f'</div>',
    unsafe_allow_html=True
)

if st.session_state.is_speaking and st.session_state.audio_b64:
    st.markdown(f'<div class="speech-sub">🗣️ "{st.session_state.speech_text}"</div>', unsafe_allow_html=True)
    audio_tag = f'<audio autoplay style="display:none;"><source src="data:audio/mp3;base64,{st.session_state.audio_b64}" type="audio/mp3"></audio>'
    st.markdown(audio_tag, unsafe_allow_html=True)
    
    # 어미 잘림 방지 + 대기 최소화 딜레이
    text_len = len(st.session_state.speech_text)
    safe_duration = max(2.2, (text_len * 0.19) + 0.8)
    time.sleep(safe_duration)
    
    st.session_state.is_speaking = False
    st.session_state.speech_text = ""
    st.session_state.audio_b64 = ""
    st.rerun()

if st.session_state.silent_alert:
    st.markdown(f'<div class="silent-banner">{st.session_state.silent_alert}</div>', unsafe_allow_html=True)
    st.session_state.silent_alert = ""

# 음성 입력 컴포넌트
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
                if (finalSentence.length >= 4) {
                    btn.innerHTML = "⚡ 입력 접수됨 · 분석 중...";
                    btn.style.boxShadow = "0 0 10px rgba(254, 240, 138, 0.4)";
                    const inputField = window.parent.document.querySelector('input[data-testid="stTextInputRootElement"] input');
                    if (inputField) {
                        inputField.value = finalSentence;
                        inputField.dispatchEvent(new Event('input', { bubbles: true }));
                        inputField.dispatchEvent(new KeyboardEvent('keydown', {'key': 'Enter', 'bubbles': true}));
                        inputField.blur();
                    }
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
            }, 1300);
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

user_input = st.text_input(
    "일상 대화 입력",
    placeholder="예: 내일 12시에 만나자",
    key="main_daily_input",
    label_visibility="collapsed"
)
if user_input and not st.session_state.is_speaking:
    process_user_speech(user_input)
    st.rerun()

hidden_vision_data = st.text_input(
    "hidden_vision_carrier",
    key="hidden_vision_carrier",
    label_visibility="collapsed"
)
if hidden_vision_data and not st.session_state.is_speaking:
    try:
        raw_bytes = base64.b64decode(hidden_vision_data)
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
    st.markdown("**📅 연동된 캘린더 일정**")
    if st.session_state.calendar_events:
        for ev in st.session_state.calendar_events:
            st.write(f"- `{ev['time']}` : {ev['title']}")
    else:
        st.caption("등록된 일정이 아직 없습니다.")
    
    st.markdown("**📝 축적된 일상 메모**")
    if st.session_state.daily_logs:
        for log in st.session_state.daily_logs:
            st.write(f"- {log}")
    else:
        st.caption("기록된 일상이 아직 없습니다.")