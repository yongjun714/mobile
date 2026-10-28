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

# ---------------------------------------------------------
# 1. 페이지 설정
# ---------------------------------------------------------
st.set_page_config(
    page_title="Ambient Core",
    page_icon="🤖",
    layout="centered",
    initial_sidebar_state="collapsed"
)

# ---------------------------------------------------------
# 2. 반응형 스타일링 (PC & 모바일 듀얼 최적화)
# ---------------------------------------------------------
st.markdown("""
<style>
    /* 공통 기본 배경 */
    .stApp {
        background-color: #0d1117;
        color: #e6edf3;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
    }
    
    /* 불필요한 Streamlit 기본 헤더/푸터 제거 */
    header, footer {visibility: hidden !important;}
    .block-container {
        padding-top: 2rem !important;
        padding-bottom: 3rem !important;
    }

    /* 카드형 컨테이너 */
    .ambient-card {
        background: #161b22;
        border: 1px solid #30363d;
        border-radius: 16px;
        padding: 24px;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
        margin-bottom: 20px;
        transition: transform 0.2s ease, border-color 0.2s ease;
    }
    .ambient-card:hover {
        border-color: #58a6ff;
    }

    /* 타이틀 및 서브텍스트 */
    .ambient-title {
        font-size: 1.8rem;
        font-weight: 700;
        letter-spacing: -0.5px;
        background: linear-gradient(90deg, #58a6ff, #bc8cff);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        margin-bottom: 6px;
    }
    .ambient-desc {
        color: #8b949e;
        font-size: 0.95rem;
        margin-bottom: 20px;
    }

    /* 자막 및 피드백 박스 */
    .speech-sub {
        background-color: #1f242c;
        border-left: 4px solid #58a6ff;
        padding: 14px 18px;
        border-radius: 8px;
        color: #f0f6fc;
        font-size: 1.05rem;
        margin-bottom: 20px;
        animation: fadeIn 0.3s ease-in-out;
    }

    /* 버튼 스타일 통일 */
    .stButton > button {
        width: 100%;
        border-radius: 12px;
        background-color: #21262d;
        color: #c9d1d9;
        border: 1px solid #30363d;
        padding: 12px 18px;
        font-weight: 600;
        font-size: 0.95rem;
        transition: all 0.2s ease;
    }
    .stButton > button:hover {
        background-color: #30363d;
        border-color: #8b949e;
        color: #ffffff;
    }

    @keyframes fadeIn {
        from { opacity: 0; transform: translateY(-4px); }
        to { opacity: 1; transform: translateY(0); }
    }

    /* 🖥️ PC 화면 전용 최적화 (768px 이상) */
    @media (min-width: 768px) {
        .block-container {
            max-width: 540px !important;
            margin: auto;
            padding-top: 3.5rem !important;
        }
        .ambient-card {
            border-radius: 20px;
            padding: 28px;
        }
    }

    /* 📱 모바일 화면 전용 최적화 (767px 이하) */
    @media (max-width: 767px) {
        .block-container {
            padding-left: 1rem !important;
            padding-right: 1rem !important;
            padding-top: 1.2rem !important;
        }
        .ambient-card {
            border-radius: 14px;
            padding: 18px;
        }
        .ambient-title {
            font-size: 1.5rem;
        }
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
# 4. 환경 변수 및 인증 로직 (Local & Cloud 지원)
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
    except Exception as e:
        return None

# ---------------------------------------------------------
# 5. 유틸리티 함수: 날씨 조회, 음성 변환, 일정 추가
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
        return "날씨 정보를 불러오지 못했습니다."

def text_to_speech_b64(text):
    tts = gTTS(text=text, lang="ko")
    fp = BytesIO()
    tts.write_to_fp(fp)
    fp.seek(0)
    return base64.b64encode(fp.read()).decode()

def add_calendar_event(summary, start_iso, end_iso):
    service = get_calendar_service()
    if not service:
        return False, "캘린더 서비스 연결 실패"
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
# 6. 메인 UI 구성
# ---------------------------------------------------------
st.markdown("""
<div class="ambient-card">
    <div class="ambient-title">🤖 Ambient Core</div>
    <div class="ambient-desc">Jarvis-inspired Ambient Voice & Vision Agent</div>
</div>
""", unsafe_allow_html=True)

# 음성 재생 처리부 (딜레이 최적화 반영)
if st.session_state.is_speaking and st.session_state.audio_b64:
    st.markdown(f'<div class="speech-sub">🗣️ "{st.session_state.speech_text}"</div>', unsafe_allow_html=True)
    
    audio_tag = f"""
    <audio autoplay style="display:none;">
        <source src="data:audio/mp3;base64,{st.session_state.audio_b64}" type="audio/mp3">
    </audio>
    """
    st.markdown(audio_tag, unsafe_allow_html=True)
    
    # 한국어 음성 마진 최적화 (어미 잘림 방지 + 대기 최소화)
    text_len = len(st.session_state.speech_text)
    safe_duration = max(2.2, (text_len * 0.20) + 0.8)
    time.sleep(safe_duration)
    
    st.session_state.is_speaking = False
    st.session_state.speech_text = ""
    st.session_state.audio_b64 = ""
    st.rerun()

# 브리핑 카드
st.markdown('<div class="ambient-card">', unsafe_allow_html=True)
st.write("### ☀️ 실시간 브리핑")
col1, col2 = st.columns(2)

with col1:
    if st.button("📢 모닝 브리핑", use_container_width=True):
        weather = get_live_weather()
        now = datetime.datetime.now().strftime("%m월 %d일 %H시 %M분")
        brief_text = f"현재 시각은 {now}이며, {weather} 오늘도 활기찬 하루 보내세요!"
        st.session_state.speech_text = brief_text
        st.session_state.audio_b64 = text_to_speech_b64(brief_text)
        st.session_state.is_speaking = True
        st.rerun()

with col2:
    if st.button("🌙 데일리 리캡", use_container_width=True):
        recap_text = "오늘 하루도 수고 많으셨습니다. 내일 예정된 일정을 위해 편안한 밤 되세요."
        st.session_state.speech_text = recap_text
        st.session_state.audio_b64 = text_to_speech_b64(recap_text)
        st.session_state.is_speaking = True
        st.rerun()
st.markdown('</div>', unsafe_allow_html=True)

# 일정 등록 카드
st.markdown('<div class="ambient-card">', unsafe_allow_html=True)
st.write("### 📅 스마트 일정 포착")
event_text = st.text_input("일정 내용 입력 (예: 내일 오후 3시 팀 미팅)", key="event_input")

if st.button("캘린더에 일정 등록", use_container_width=True):
    if event_text.strip():
        # 기본 내일 1시간 일정으로 예시 등록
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