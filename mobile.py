import streamlit as st
import datetime
import base64
import time
import requests
from io import BytesIO
from gtts import gTTS
from google.oauth2 import service_account
from googleapiclient.discovery import build
import google.generativeai as genai
import streamlit.components.v1 as components

# ---------------------------------------------------------
# 1. 페이지 설정
# ---------------------------------------------------------
st.set_page_config(
    page_title="Ambient Core",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ---------------------------------------------------------
# 2. 자비스 원형 펄스 코어 & 반응형 좌우 대칭 CSS
# ---------------------------------------------------------
st.markdown("""
<style>
    /* 배경 설정 */
    .stApp {
        background-color: #05070a;
        color: #ffffff;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
    header, footer {visibility: hidden !important;}

    /* 🖥️ PC 환경: 좌우 대칭 정중앙 배치 (최대 너비 640px) */
    @media (min-width: 768px) {
        .block-container {
            max-width: 640px !important;
            margin-left: auto !important;
            margin-right: auto !important;
            padding-top: 2rem !important;
            padding-bottom: 3rem !important;
        }
    }

    /* 📱 모바일 환경: 여백 없는 풀스크린 */
    @media (max-width: 767px) {
        .block-container {
            width: 100% !important;
            padding: 1rem 12px 2rem 12px !important;
        }
    }

    /* 🔮 자비스 원형 코어 컨테이너 */
    .core-container {
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        margin: 20px 0 30px 0;
    }

    /* 펄스 애니메이션 원 (Core Orb) */
    .jarvis-circle {
        width: 130px;
        height: 130px;
        border-radius: 50%;
        background: radial-gradient(circle, rgba(0, 240, 255, 0.8) 0%, rgba(0, 110, 255, 0.4) 60%, rgba(0, 0, 0, 0) 75%);
        box-shadow: 0 0 35px rgba(0, 240, 255, 0.6), inset 0 0 25px rgba(0, 240, 255, 0.8);
        border: 2px solid rgba(0, 240, 255, 0.7);
        animation: pulseCore 3s infinite ease-in-out;
        display: flex;
        align-items: center;
        justify-content: center;
        position: relative;
    }

    /* 원 내부 회전 링 효과 */
    .jarvis-circle::before {
        content: '';
        position: absolute;
        width: 154px;
        height: 154px;
        border-radius: 50%;
        border: 1px dashed rgba(0, 240, 255, 0.35);
        animation: rotateRing 14s linear infinite;
    }

    @keyframes pulseCore {
        0% { transform: scale(0.96); box-shadow: 0 0 25px rgba(0, 240, 255, 0.4); }
        50% { transform: scale(1.05); box-shadow: 0 0 50px rgba(0, 240, 255, 0.85); }
        100% { transform: scale(0.96); box-shadow: 0 0 25px rgba(0, 240, 255, 0.4); }
    }

    @keyframes rotateRing {
        0% { transform: rotate(0deg); }
        100% { transform: rotate(360deg); }
    }

    /* 타이틀 */
    .core-title {
        font-size: 1.5rem;
        font-weight: 800;
        letter-spacing: 2px;
        color: #00f0ff;
        text-shadow: 0 0 10px rgba(0, 240, 255, 0.5);
        margin-top: 18px;
        text-align: center;
    }

    /* 카드 박스 */
    .ambient-panel {
        background: rgba(13, 17, 23, 0.85);
        border: 1px solid #1f2937;
        border-radius: 16px;
        padding: 20px;
        margin-bottom: 16px;
        backdrop-filter: blur(8px);
    }

    /* 음성 자막 */
    .speech-sub {
        background: rgba(0, 240, 255, 0.08);
        border-left: 3px solid #00f0ff;
        padding: 12px 16px;
        border-radius: 6px;
        color: #e0faff;
        font-size: 0.95rem;
        text-align: left;
        margin-bottom: 16px;
    }

    /* 버튼 스타일 */
    .stButton > button {
        width: 100%;
        border-radius: 10px;
        background: #111827;
        color: #00f0ff;
        border: 1px solid rgba(0, 240, 255, 0.3);
        padding: 12px 14px;
        font-weight: 600;
        font-size: 0.95rem;
        transition: all 0.2s ease;
    }
    .stButton > button:hover {
        background: rgba(0, 240, 255, 0.15);
        border-color: #00f0ff;
        box-shadow: 0 0 12px rgba(0, 240, 255, 0.3);
    }
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 3. 세션 상태 초기화
# ---------------------------------------------------------
if "is_speaking" not in st.session_state:
    st.session_state.is_speaking = False
if "speech_text" not in st.session_state:
    st.session_state.speech_text = ""
if "audio_b64" not in st.session_state:
    st.session_state.audio_b64 = ""

# ---------------------------------------------------------
# 4. Secrets 및 인증
# ---------------------------------------------------------
def get_secret(key, default=None):
    if key in st.secrets:
        return st.secrets[key]
    return default

GEMINI_KEY = get_secret("GEMINI_KEY")
CALENDAR_ID = get_secret("CALENDAR_ID", "primary")

if GEMINI_KEY:
    genai.configure(api_key=GEMINI_KEY)

def get_calendar_service():
    scopes = ["https://www.googleapis.com/auth/calendar"]
    try:
        if "gcp_service_account" in st.secrets:
            sa_info = dict(st.secrets["gcp_service_account"])
            creds = service_account.Credentials.from_service_account_info(sa_info, scopes=scopes)
        else:
            creds = service_account.Credentials.from_service_account_file("service_account.json", scopes=scopes)
        return build("calendar", "v3", credentials=creds)
    except Exception:
        return None

# ---------------------------------------------------------
# 5. 핵심 함수 (날씨, TTS, 캘린더)
# ---------------------------------------------------------
def get_live_weather(lat=37.5665, lon=126.9780):
    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true&timezone=Asia%2FSeoul"
    try:
        res = requests.get(url, timeout=5).json()
        curr = res.get("current_weather", {})
        temp = curr.get("temperature", "--")
        code = curr.get("weathercode", 0)
        desc = "맑음" if code == 0 else "구름 조금" if code in [1, 2, 3] else "비/눈"
        return f"서울 기온 {temp}도, 날씨는 {desc}입니다."
    except Exception:
        return "기상 정보를 가져오지 못했습니다."

def text_to_speech_b64(text):
    tts = gTTS(text=text, lang="ko")
    fp = BytesIO()
    tts.write_to_fp(fp)
    fp.seek(0)
    return base64.b64encode(fp.read()).decode()

def add_calendar_event(summary, start_iso, end_iso):
    service = get_calendar_service()
    if not service:
        return False, "캘린더 연동 실패"
    event = {
        "summary": summary,
        "start": {"dateTime": start_iso, "timeZone": "Asia/Seoul"},
        "end": {"dateTime": end_iso, "timeZone": "Asia/Seoul"},
    }
    try:
        created = service.events().insert(calendarId=CALENDAR_ID, body=event).execute()
        return True, created.get("htmlLink")
    except Exception as e:
        return False, str(e)

# ---------------------------------------------------------
# 6. 상단 원형 코어 (Orb)
# ---------------------------------------------------------
st.markdown("""
<div class="core-container">
    <div class="jarvis-circle"></div>
    <div class="core-title">AMBIENT CORE</div>
</div>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 7. 음성 재생 처리부 (딜레이 최적화)
# ---------------------------------------------------------
if st.session_state.is_speaking and st.session_state.audio_b64:
    st.markdown(f'<div class="speech-sub">🗣️ "{st.session_state.speech_text}"</div>', unsafe_allow_html=True)
    
    audio_tag = f"""
    <audio autoplay style="display:none;">
        <source src="data:audio/mp3;base64,{st.session_state.audio_b64}" type="audio/mp3">
    </audio>
    """
    st.markdown(audio_tag, unsafe_allow_html=True)
    
    text_len = len(st.session_state.speech_text)
    safe_duration = max(2.0, (text_len * 0.19) + 0.8)
    time.sleep(safe_duration)
    
    st.session_state.is_speaking = False
    st.session_state.speech_text = ""
    st.session_state.audio_b64 = ""
    st.rerun()

# ---------------------------------------------------------
# 8. 실시간 브리핑 카드 (2열 대칭)
# ---------------------------------------------------------
st.markdown('<div class="ambient-panel">', unsafe_allow_html=True)
c1, c2 = st.columns(2)

with c1:
    if st.button("📢 모닝 브리핑", use_container_width=True):
        weather = get_live_weather()
        now = datetime.datetime.now().strftime("%m월 %d일 %H시 %M분")
        text = f"현재 시각은 {now}이며, {weather} 오늘도 활기찬 하루 되세요."
        st.session_state.speech_text = text
        st.session_state.audio_b64 = text_to_speech_b64(text)
        st.session_state.is_speaking = True
        st.rerun()

with c2:
    if st.button("🌙 데일리 리캡", use_container_width=True):
        recap = "오늘 하루도 수고 많으셨습니다. 편안한 밤 보내세요."
        st.session_state.speech_text = recap
        st.session_state.audio_b64 = text_to_speech_b64(recap)
        st.session_state.is_speaking = True
        st.rerun()
st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 9. 상시 음성 인식 UI
# ---------------------------------------------------------
st.markdown('<div class="ambient-panel">', unsafe_allow_html=True)
components.html("""
<div style="display:flex; flex-direction:column; align-items:center; gap:8px;">
    <button id="listenBtn" style="width:100%; padding:11px; border-radius:8px; background:#0d1117; color:#00f0ff; border:1px solid rgba(0,240,255,0.4); font-weight:700; cursor:pointer;">
        🎙️ 상시 음성 청취 시작
    </button>
    <div id="transcriptBox" style="width:100%; min-height:36px; background:#05070a; border:1px solid #1f2937; border-radius:6px; padding:8px 12px; font-size:0.85rem; color:#8b949e; text-align:left;">
        주변 음성을 감지 대기 중...
    </div>
</div>

<script>
    const btn = document.getElementById('listenBtn');
    const box = document.getElementById('transcriptBox');
    let recognizing = false;
    let recognition;

    if ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window) {
        const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
        recognition = new SpeechRec();
        recognition.lang = 'ko-KR';
        recognition.continuous = true;
        recognition.interimResults = true;

        recognition.onresult = function(event) {
            let interim = '';
            for (let i = event.resultIndex; i < event.results.length; ++i) {
                if (event.results[i].isFinal) {
                    box.innerText = "🗣️ " + event.results[i][0].transcript;
                } else {
                    interim += event.results[i][0].transcript;
                    box.innerText = "..." + interim;
                }
            }
        };

        recognition.onerror = function() {
            recognizing = false;
            btn.innerText = "🎙️ 상시 음성 청취 시작";
        };

        btn.onclick = function() {
            if (recognizing) {
                recognition.stop();
                recognizing = false;
                btn.innerText = "🎙️ 상시 음성 청취 시작";
            } else {
                recognition.start();
                recognizing = true;
                btn.innerText = "🛑 청취 중지";
            }
        };
    } else {
        box.innerText = "이 브라우저는 음성 인식을 지원하지 않습니다.";
    }
</script>
""", height=115)
st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 10. 스마트 일정 등록
# ---------------------------------------------------------
st.markdown('<div class="ambient-panel">', unsafe_allow_html=True)
event_text = st.text_input("일정 등록", placeholder="예: 내일 오후 3시 팀 미팅", label_visibility="collapsed")

if st.button("캘린더에 일정 등록", use_container_width=True):
    if event_text.strip():
        tomorrow = datetime.datetime.now() + datetime.timedelta(days=1)
        start_time = tomorrow.replace(hour=15, minute=0, second=0).isoformat()
        end_time = tomorrow.replace(hour=16, minute=0, second=0).isoformat()
        
        ok, res = add_calendar_event(event_text, start_time, end_time)
        if ok:
            msg = f"'{event_text}' 일정이 구글 캘린더에 등록되었습니다."
            st.success(msg)
            st.session_state.speech_text = msg
            st.session_state.audio_b64 = text_to_speech_b64(msg)
            st.session_state.is_speaking = True
            st.rerun()
        else:
            st.error(f"등록 실패: {res}")
st.markdown('</div>', unsafe_allow_html=True)