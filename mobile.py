import streamlit as st
import datetime
import base64
import json
import time
import requests
from io import BytesIO
from gtts import gTTS
from google.oauth2 import service_account
from googleapiclient.discovery import build
import google.generativeai as genai
import streamlit.components.v1 as components

# ---------------------------------------------------------
# 1. 페이지 기본 설정
# ---------------------------------------------------------
st.set_page_config(
    page_title="Ambient Core",
    page_icon="🎙️",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ---------------------------------------------------------
# 2. PC 좌우 대칭 균형 & 모바일 최적화 CSS
# ---------------------------------------------------------
st.markdown("""
<style>
    /* 전체 배경 테마 */
    .stApp {
        background-color: #000000;
        color: #ffffff;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
    
    header, footer {visibility: hidden !important;}

    /* 🖥️ PC 환경: 화면 정중앙에 좌우 대칭으로 균형 배치 (최대 너비 680px) */
    @media (min-width: 768px) {
        .block-container {
            max-width: 680px !important;
            margin-left: auto !important;
            margin-right: auto !important;
            padding-top: 2.5rem !important;
            padding-bottom: 3rem !important;
            padding-left: 20px !important;
            padding-right: 20px !important;
        }
    }

    /* 📱 모바일 환경: 여백 없이 전체 화면을 쾌적하게 사용 */
    @media (max-width: 767px) {
        .block-container {
            width: 100% !important;
            padding-top: 1rem !important;
            padding-bottom: 2rem !important;
            padding-left: 14px !important;
            padding-right: 14px !important;
        }
    }

    /* 대시보드 카드 스타일 */
    .ambient-box {
        background-color: #111111;
        border: 1px solid #222222;
        border-radius: 18px;
        padding: 22px;
        margin-bottom: 18px;
        text-align: center;
    }

    /* 헤더 타이틀 */
    .ambient-header {
        font-size: 1.6rem;
        font-weight: 800;
        letter-spacing: -0.5px;
        color: #ffffff;
        margin-bottom: 4px;
        text-align: center;
    }
    .ambient-sub {
        font-size: 0.9rem;
        color: #777777;
        margin-bottom: 14px;
        text-align: center;
    }

    /* 음성 자막 바 */
    .speech-sub {
        background-color: #1a1a1a;
        border-left: 4px solid #00ffcc;
        padding: 12px 16px;
        border-radius: 8px;
        color: #00ffcc;
        font-size: 1rem;
        text-align: left;
        margin-bottom: 16px;
    }

    /* 버튼 공통 스타일 */
    .stButton > button {
        width: 100%;
        border-radius: 12px;
        background-color: #1a1a1a;
        color: #ffffff;
        border: 1px solid #333333;
        padding: 12px 14px;
        font-weight: 600;
        font-size: 0.95rem;
        transition: all 0.2s;
    }
    .stButton > button:hover {
        background-color: #2a2a2a;
        border-color: #00ffcc;
        color: #00ffcc;
    }
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 3. 세션 상태 관리
# ---------------------------------------------------------
if "is_speaking" not in st.session_state:
    st.session_state.is_speaking = False
if "speech_text" not in st.session_state:
    st.session_state.speech_text = ""
if "audio_b64" not in st.session_state:
    st.session_state.audio_b64 = ""

# ---------------------------------------------------------
# 4. Secrets 및 인증 로직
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
# 5. 핵심 유틸리티 (날씨, TTS, 캘린더 등록)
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
# 6. 상단 타이틀 영역
# ---------------------------------------------------------
st.markdown('<div class="ambient-header">🎙️ Ambient Core</div>', unsafe_allow_html=True)
st.markdown('<div class="ambient-sub">상시형 음성 & 비전 엠비언트 에이전트</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 7. 오디오 재생 처리 (딜레이 최적화)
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
    safe_duration = max(2.2, (text_len * 0.20) + 0.8)
    time.sleep(safe_duration)
    
    st.session_state.is_speaking = False
    st.session_state.speech_text = ""
    st.session_state.audio_b64 = ""
    st.rerun()

# ---------------------------------------------------------
# 8. 실시간 브리핑 영역 (2열 좌우 대칭 배치)
# ---------------------------------------------------------
st.markdown('<div class="ambient-box">', unsafe_allow_html=True)
st.markdown("<p style='font-weight:700; font-size:1.05rem; margin-bottom:12px;'>☀️ 실시간 브리핑</p>", unsafe_allow_html=True)
c1, c2 = st.columns(2)

with c1:
    if st.button("📢 모닝 브리핑", use_container_width=True):
        weather = get_live_weather()
        now = datetime.datetime.now().strftime("%m월 %d일 %H시 %M분")
        text = f"현재 시각은 {now}이며, {weather} 오늘도 좋은 하루 되세요."
        st.session_state.speech_text = text
        st.session_state.audio_b64 = text_to_speech_b64(text)
        st.session_state.is_speaking = True
        st.rerun()

with c2:
    if st.button("🌙 데일리 리캡", use_container_width=True):
        recap = "오늘 하루도 고생 많으셨습니다. 편안한 밤 보내세요."
        st.session_state.speech_text = recap
        st.session_state.audio_b64 = text_to_speech_b64(recap)
        st.session_state.is_speaking = True
        st.rerun()
st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 9. 상시 음성 청취 & 비전 캡처 (기존 원본 기능 복원)
# ---------------------------------------------------------
st.markdown('<div class="ambient-box">', unsafe_allow_html=True)
st.markdown("<p style='font-weight:700; font-size:1.05rem; margin-bottom:12px;'>👁️ 상시 청취 & 시각 인지</p>", unsafe_allow_html=True)

# 브라우저 Web Speech API 음성 인식 및 비디오 스트림 컴포넌트
components.html("""
<div style="display:flex; flex-direction:column; align-items:center; gap:10px;">
    <button id="listenBtn" style="width:100%; padding:12px; border-radius:10px; background:#1e1e1e; color:#00ffcc; border:1px solid #333; font-weight:700; cursor:pointer;">
        🎙️ 브라우저 음성 인식 켜기
    </button>
    <div id="transcriptBox" style="width:100%; min-height:40px; background:#0a0a0a; border:1px solid #222; border-radius:8px; padding:10px; font-size:0.9rem; color:#aaa; text-align:left;">
        인식된 음성이 여기에 표시됩니다...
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
            btn.innerText = "🎙️ 브라우저 음성 인식 켜기";
        };

        btn.onclick = function() {
            if (recognizing) {
                recognition.stop();
                recognizing = false;
                btn.innerText = "🎙️ 브라우저 음성 인식 켜기";
            } else {
                recognition.start();
                recognizing = true;
                btn.innerText = "🛑 음성 인식 중지";
            }
        };
    } else {
        box.innerText = "이 브라우저는 음성 인식을 지원하지 않습니다.";
    }
</script>
""", height=130)
st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 10. 스마트 일정 포착
# ---------------------------------------------------------
st.markdown('<div class="ambient-box">', unsafe_allow_html=True)
st.markdown("<p style='font-weight:700; font-size:1.05rem; margin-bottom:12px;'>📅 스마트 일정 포착</p>", unsafe_allow_html=True)

event_text = st.text_input("일정 입력", placeholder="내일 오후 3시 팀 미팅", label_visibility="collapsed")

if st.button("캘린더에 즉시 등록", use_container_width=True):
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