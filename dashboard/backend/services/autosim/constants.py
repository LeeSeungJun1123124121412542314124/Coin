"""시뮬레이터 규칙 상수. 점수·계획 값을 바꾸면 새 ruleset 버전을 만든다 (스펙 부록 A)."""

from __future__ import annotations

RULESETS = ("1.0", "1.1")   # 자동 실행은 둘을 나란히 돌린다 (스펙 9절, 6-1절)
DEFAULT_RULESET = "1.0"

HOUR_MS = 3_600_000
DAY_MS = 86_400_000

INTERVAL_MS: dict[str, int] = {
    "1h": HOUR_MS, "4h": 4 * HOUR_MS, "12h": 12 * HOUR_MS, "1d": DAY_MS, "3d": 3 * DAY_MS, "1w": 7 * DAY_MS,
}

# 분석 봉 -> 상위 봉 (역산값, 스펙 4절)
HTF_OF: dict[str, str] = {"1h": "12h", "4h": "3d", "1d": "1w"}

# WHY(외부제약): 바이낸스 봉 정렬. 12h는 UTC 0시·12시, 3d는 1970-01-02 00:00 UTC부터 72시간, 1w는 월요일 00:00 UTC 시작
BUCKET_OFFSET_MS: dict[str, int] = {"12h": 0, "3d": DAY_MS, "1w": 4 * DAY_MS}

# ---- 봉 수 (스펙 4절) ----
LTF_BARS = 600
HTF_BARS = 200
MIN_LTF_BARS = 60   # 이보다 적으면 분석하지 않는다
MIN_HTF_BARS = 60   # 이보다 적으면 HTF 항은 0이고 missing

# ---- 공통 정의 (부록 A-1) ----
SWING_K = 5
EMA_N = 20
EMA_LAG = 10
ATR_N = 14
WYCKOFF_RANGE_BARS = 19

# ---- htf_ltf (A-2), ict (A-3) ----
HTF_LTF_W_STRUCT = 12
HTF_LTF_W_SLOPE = 8
ICT_BASE = 47
ICT_W_D_LTF = 5
ICT_W_E_LTF = 3
ICT_W_SLOPE_LTF = 11
ICT_W_D_HTF = 5
ICT_EVENT_K = 3

# ---- onchain (A-4) ----
ONCHAIN_BASE = 52
ONCHAIN_W = {"zp20": 6, "zcf20": 7, "fr": -3, "zoi20": 4, "c_x_o": 2, "lsr_c20": -2}
ONCHAIN_TERM_CLIP = 3
ONCHAIN_WINDOW = 20
ONCHAIN_STD_BARS = 50
FUNDING_UNIT = 0.0001
LSR_CHANGE_SCALE = 5

# ---- vpa (A-5) ----
VPA_BASE = 45
VPA_SELL_CLIMAX_PTS = 12.5
VPA_BUY_CLIMAX_PTS = -6.25
VPA_SWEEP_PTS = 12.5
VPA_SWEEP_NET = 3
VPA_EST_PTS = 6.25
VPA_EST_THRESHOLD = 0.03
VPA_SWING_K = 2
VPA_CLIMAX_LOOKBACK = 20
VPA_CLIMAX_VOL_MULT = 3
VPA_CLIMAX_RANGE_MULT = 1.5
VPA_SWEEP_BARS = 30
VPA_SWEEP_MIN_AGE = 3
VPA_SWEEP_MAX_AGE = 50

# ---- wyckoff (A-6) ----
WYCKOFF_POS_HI = 0.7
WYCKOFF_POS_LO = 0.2
WYCKOFF_POS_PTS = 6.25
WYCKOFF_UD_THRESHOLD = 0.1
WYCKOFF_UD_PTS = 12.5

# ---- safety (A-7): (임계값, 감점). 같은 항목의 해당 줄은 모두 누적한다 ----
SAFETY_START = 97
SAFETY_MIN = 5
SAFETY_DAYS_MAX = 366
SAFETY_MCAP = ((1e8, 12), (1e9, 4), (5e9, 1))          # 미만
SAFETY_QV24 = ((1e6, 3), (1e7, 7), (1e8, 6), (1e9, 2))  # 미만
SAFETY_SPIKES = ((5, 10), (10, 9), (50, 1))             # 이상
SAFETY_MAXUP = ((30, 5), (50, 6), (100, 9))             # 이상
SAFETY_VCV = ((1, 6), (2, 10), (4, 4))                  # 이상
SAFETY_VOL = ((250, 6),)                                # 이상
SAFETY_SHORT_DAYS = (200, 3)                            # 미만
SAFETY_SPIKE_RETURN = 0.15

# ---- 합산·판정 (스펙 5절, 역산값) ----
WEIGHTS = {"htf_ltf": 1.00, "onchain": 1.25, "vpa": 1.25, "ict": 1.00, "wyckoff": 1.00}
WEIGHT_SUM = 5.5
# (safety 미만 경계, 끌어당김 비율). 첫 줄부터 맞는 것을 쓴다
SAFETY_PULL = ((40, 0.30), (70, 0.12))
LONG_MIN = 53
SHORT_MAX = 47

# ---- 가격 후보 (A-8)와 계획 (스펙 6절) ----
LEVEL_SWINGS = 3            # LTF 스윙 고점·저점을 최근 것부터 몇 개씩
LEVEL_RANGE_BARS = 20
STOP_MIN_ATR = 1.0          # 손절은 종가에서 ATR 1배 이상
ENTRY_B_MIN_ATR = 0.25      # 진입 B는 A에서 ATR 0.25배 이상
ENTRY_A_WEIGHT = 0.3        # 진입 A 30%, B 70%
TP_FALLBACK_R = 2           # 저항 후보가 없을 때 TP1 = 평균 진입가 + 2R
MIN_RR = 1.0
RISK_FREE_MIN_R = 0.5       # 규칙 1.1: 본절 전환가는 A에서 0.5R 이상 (스펙 6-1절, 결과를 보기 전에 정한 값)

# ---- 진입 금액·손익 (스펙 8절) ----
START_EQUITY = 10_000.0
FEE_RATE = 0.0005           # 시장가 체결 금액의 0.05% (바이낸스 선물 VIP 0 taker)
LIQ_STOP_MARGIN = 0.8       # 손절 폭이 청산 폭의 80% 안에 오도록 레버리지를 정한다

# ---- 추적 (스펙 7절) ----
EXIT_RISK_FREE_PCT = 0.25   # 본절 전환가에서 기준 수량의 25%
EXIT_TP1_PCT = 0.50         # TP1에서 기준 수량의 50% (TP2가 없으면 남은 전량)
EXPIRY_LTF_BARS = 100       # 진입 뒤 LTF 100봉이 지나면 전량 청산
