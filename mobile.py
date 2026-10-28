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

client = genai.Client(api_key=GEMINI_API_KEY)