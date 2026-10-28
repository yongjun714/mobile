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
    page_icon="✨",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ---------------------------------------------------------
# 2. 모던 하이엔드 엠비언트 디자인 (Apple/OpenAI 스타일)
# ---------------------------------------------------------
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Pretendard:wght@300;400;600;700&display=swap');

    /* 글로벌 스타일 */
    .stApp {
        background: radial-gradient(circle at 50% 20%, #0d131f 0%, #030508 100%);
        color: #f1f5f9;
        font-family: 'Pretendard', -apple-system, BlinkMacSystemFont, sans-serif;
    }
    
    header, footer {visibility: hidden !important;}

    /* 🖥️ PC 환경: 중앙 대칭 슬림 기기 뷰 (최대 너비 480px) */
    @media (min-width: 768px) {
        .block-container {
            max-width: 480px !important;
            margin: auto !important;
            padding-top: 3.5rem !important;
            padding-bottom: 4rem !important;
        }
    }

    /* 📱 모바일 환경: 여백 최적화 풀스크린 */
    @media (max-width: 767px) {
        .block-container {
            width: 100% !important;
            padding: 1.5rem 16px 2.5rem 16px !important;
        }
    }

    /* ✨ 현대적인 다이나믹 오로라 오브 */
    .orb-wrapper {
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        margin: 15px 0 35px 0;
    }

    .modern-orb {
        width: 120px;
        height: 120px;
        border-radius: 50%;
        background: radial-gradient(circle at 35% 35%, #70a6ff 0%, #3b82f6 40%, #1e1b4b 80%, #0b0f19 100%);
        box-shadow: 
            0 0 60px rgba(59, 130, 246, 0.45),
            0 0 100px rgba(147, 51, 234, 0.25),
            inset -10px -10px 25px rgba(0, 0, 0, 0.8),
            inset 8px 8px 18px rgba(255, 255, 255, 0.4);
        animation: breathGlow 4s ease-in-out infinite alternate;
        position: relative;
    }

    .modern-orb::after {
        content: '';
        position: absolute;
        top: -12px; left: -12px; right: -12px; bottom: -12px;
        border-radius: 50%;
        border: 1px solid rgba(255, 255, 255, 0.08);
        animation: spinSlow 20s linear infinite;
    }

    @keyframes breathGlow {
        0% { transform: scale(0.96); filter: brightness(0.95); }
        100% { transform: scale(1.04); filter: brightness(1.15); box-shadow: 0 0 80px rgba(59, 130, 246, 0.65), 0 0 120px rgba(147, 51, 234, 0.4); }
    }

    @keyframes spinSlow {
        0% { transform: rotate(0deg); }
        100% { transform: rotate(360deg); }
    }

    /* 미니멀 헤더 */
    .ambient-brand {
        margin-top: 18px;
        font-size: 1.15rem;
        font-weight: 600;
        letter-spacing: 3px;
        text-transform: uppercase;
        color: #94a3b8;
    }

    /* 글래스모피즘 카드 패널 */
    .glass-card {
        background: rgba(18, 24, 38, 0.6);
        border: 1px solid rgba(255, 255, 255, 0.07);
        border-radius: 20px;
        padding: 20px;
        margin-bottom: 18px;
        backdrop-filter: blur(20px);
        box-shadow: 0 12px 30px rgba(0, 0, 0, 0.3);
    }

    /* 부드러운 음성 자막 바 */
    .speech-sub {
        background: rgba(59, 130, 246, 0.12);
        border: 1px solid rgba(59, 130, 246, 0.25);
        color: #e2e8f0;
        padding: 14px 18px;
        border-radius: 14px;
        font-size: 0.95rem;
        line-height: 1.5;
        margin-bottom: 20px;
        backdrop-filter: blur(10px);
    }

    /* 버튼 모던 리디자인 */
    .stButton > button {
        width: 100%;
        border-radius: 14px;
        background: rgba(255, 255, 255, 0.05);
        color: #f8fafc;
        border: 1px solid rgba(255, 255, 255, 0.08);
        padding: 13px 18px;
        font-weight: 500;
        font-size: 0.92rem;
        transition: all 0.25s cubic-bezier(0.4, 0, 0.2, 1);
    }
    .stButton > button:hover {
        background: rgba(255, 255, 255, 0.12);
        border-color: rgba(255, 255, 255, 0.2);
        transform: translateY(-1px);
        color: #ffffff;
    }

    /* 텍스트 입력창 다듬기 */
    .stTextInput > div > div > input {
        border-radius: 14px !important;
        background-color: rgba(255, 255, 255, 0.04) !important;
        border: 1px solid rgba(255, 255, 255, 0.1) !important;
        color: #f8fafc !important;
        padding: 12px 16px !important;
    }
    .stTextInput > div > div > input:focus {
        border-color: #60a5fa !important;
        box-shadow: 0 0 0 2px rgba(96, 165, 250, 0.2) !important;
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
# 5. 핵심 유틸리티
# ---------------------------------------------------------
def get_live_weather(lat=37.5665, lon=126.9780):
    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true&timezone=Asia%2FSeoul"
    try:
        res = requests.get(url, timeout=5).json()
        curr = res.get("current_weather", {})
        temp = curr.get("temperature", "--")
        code = curr.get("weathercode", 0)
        desc = "맑음" if code == 0 else "구름 조금" if code in [1, 2, 3] else "흐림/강수"
        return f"현재 서울은 {temp}도이며, 날씨는 {desc}입니다."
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
# 6. 상단 다이나믹 오브 (Orb Header)
# ---------------------------------------------------------
st.markdown("""
<div class="orb-wrapper">
    <div class="modern-orb"></div>
    <div class="ambient-brand">Ambient Core</div>
</div>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 7. 오디오 재생 처리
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
# 8. 실시간 브리핑 영역 (글래스 카드)
# ---------------------------------------------------------
st.markdown('<div class="glass-card">', unsafe_allow_html=True)
c1, c2 = st.columns(2)

with c1:
    if st.button("☀️ 모닝 브리핑", use_container_width=True):
        weather = get_live_weather()
        now = datetime.datetime.now().strftime("%m월 %d일 %H시 %M분")
        text = f"{now} 기준, {weather} 좋은 하루 보내세요."
        st.session_state.speech_text = text
        st.session_state.audio_b64 = text_to_speech_b64(text)
        st.session_state.is_speaking = True
        st.rerun()

with c2:
    if st.button("🌙 데일리 리캡", use_container_width=True):
        recap = "오늘 하루도 수고 많으셨습니다. 편안한 밤 되세요."
        st.session_state.speech_text = recap
        st.session_state.audio_b64 = text_to_speech_b64(recap)
        st.session_state.is_speaking = True
        st.rerun()
st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 9. 상시 음성 청취 (심플 다크 UI)
# ---------------------------------------------------------
st.markdown('<div class="glass-card">', unsafe_allow_html=True)
components.html("""
<div style="display:flex; flex-direction:column; gap:10px;">
    <button id="listenBtn" style="width:100%; padding:13px; border-radius:12px; background:rgba(255,255,255,0.06); color:#f1f5f9; border:1px solid rgba(255,255,255,0.12); font-weight:600; cursor:pointer; transition:0.2s;">
        🎙️ 음성 인식 켜기
    </button>
    <div id="transcriptBox" style="width:100%; min-height:44px; background:rgba(0,0,0,0.3); border:1px solid rgba(255,255,255,0.05); border-radius:10px; padding:10px 14px; font-size:0.88rem; color:#94a3b8; box-sizing:border-box;">
        음성을 들을 준비가 되었습니다.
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
            btn.innerText = "🎙️ 음성 인식 켜기";
            btn.style.background = "rgba(255,255,255,0.06)";
            btn.style.borderColor = "rgba(255,255,255,0.12)";
        };

        btn.onclick = function() {
            if (recognizing) {
                recognition.stop();
                recognizing = false;
                btn.innerText = "🎙️ 음성 인식 켜기";
                btn.style.background = "rgba(255,255,255,0.06)";
                btn.style.borderColor = "rgba(255,255,255,0.12)";
            } else {
                recognition.start();
                recognizing = true;
                btn.innerText = "🛑 청취 중단";
                btn.style.background = "rgba(239,68,68,0.15)";
                btn.style.borderColor = "rgba(239,68,68,0.4)";
            }
        };
    } else {
        box.innerText = "이 브라우저는 실시간 음성 인식을 지원하지 않습니다.";
    }
</script>
""", height=125)
st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------------------------------------
# 10. 스마트 일정 등록
# ---------------------------------------------------------
st.markdown('<div class="glass-card">', unsafe_allow_html=True)
event_text = st.text_input("일정 등록", placeholder="등록할 일정 내용 (예: 내일 오후 3시 팀 미팅)", label_visibility="collapsed")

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