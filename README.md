# 🩺 AI 시스템 진단 에이전트 (AIOps 미니)

Linux(메인)/Windows(서브) 시스템이 느려지면 AI 에이전트가 도구를 스스로 호출해 원인을 자율 진단하고, 텔레그램 승인 후 조치하며, 진단 정확도를 정량 추적하는 크로스플랫폼 AIOps 툴.

## 컨셉

- 수집 계층을 **어댑터로 추상화**: Linux를 메인 대상으로, Windows는 서브로 확장성 증명
- AI 에이전트는 OS를 몰라도 동일 인터페이스(`get_disk_usage()` 등)로 호출
- 핵심 차별점: "API 한 번 호출"이 아니라 **AI가 도구를 골라 멀티스텝 추론 + 진단 정확도 정량화**

```
[진단 에이전트 - 공통 로직]
        ↓ (도구 인터페이스 동일)
[플랫폼 어댑터]
  └─ PsutilCollector  ← 공통: CPU·메모리·프로세스·디스크·디스크 I/O·네트워크 (psutil)
       ├─ LinuxCollector   ← 메인: systemctl·journalctl
       └─ WindowsCollector ← 서브: Windows 서비스 (이벤트로그는 미지원)
```

### 에이전트 도구

| 도구 | 내용 |
|---|---|
| `get_cpu_percent` | 시스템 전체 CPU 사용률 |
| `get_memory_detail` | 메모리 사용률, 여유 메모리, 스왑, 커밋/커밋 한도 |
| `get_memory_by_app` | 프로세스 이름별 메모리 합계 (Windows는 앱별 커밋 기여량 포함) |
| `get_top_processes` | CPU 또는 메모리(`sort_by`) 기준 상위 프로세스 |
| `get_disk_usage` | 디스크 용량 |
| `get_disk_io` | 1초간 읽기/쓰기 MB/s, IOPS (Linux는 busy %) |
| `get_network_summary` | 연결 상태 분포, 연결이 몰린 IP·포트·프로세스, 인터페이스 오류 |
| `check_service_status` | 서비스 상태 (Linux는 재시작 횟수 포함) |
| `read_recent_logs` | 최근 시스템 로그 (Linux만, Windows는 미지원 에러 반환) |

### 진단 시작 조건 (임계값)

한 번 튄 값은 무시하고, **열기 기준을 정해진 횟수만큼 연속으로 넘을 때만** 진단한다. 닫기 기준을 따로 둬서 경계선에서 경보가 반복되지 않게 한다(히스테리시스).

| 지표 | 열기 | 닫기 | 연속 횟수 (30초 주기) |
|---|---|---|---|
| CPU 사용률 | 90% 이상 | 80% 미만 | 10회 (5분) |
| 여유 메모리 | 5% 미만 | 8% 이상 | 4회 (2분) |
| 커밋 / 커밋 한도 | 95% 이상 | 90% 미만 | 4회 (2분) |
| 디스크 사용률 | 90% 이상 | 85% 미만 | 1회 |

- 메모리는 사용률이 아니라 **여유 메모리**와 **커밋**으로 본다. 사용률은 캐시 때문에 평소에도 높게 나온다.
- 기본값은 개발 PC(16GB, 평소 여유 메모리 약 10%, 커밋 약 85%) 기준 임시값이다. 기준선 데이터를 모은 뒤 다시 조정한다.
- 모든 값은 `.env`에서 바꿀 수 있다 (`CPU_OPEN`, `MEM_AVAILABLE_CLOSE`, `COMMIT_SUSTAIN` 등, `.env.example` 참고).

### 진단 출력

에이전트는 도구를 자유롭게 호출한 뒤, 최종 답변을 structured outputs(`output_config.format`)로 고정된 JSON으로 낸다.

```json
{
  "summary": "...", "root_cause": "...", "evidence": ["..."],
  "confidence": "low | medium | high",
  "action": { "description": "...", "risk_level": "low | medium | high" }
}
```

조치는 **제안만** 한다 (`action_proposed`에 저장). 실행 경로는 없다.

### 텔레그램 알림과 정확도 추적 (Phase 3)

진단이 끝나면 텔레그램으로 원인·근거·조치 제안을 보내고, 버튼으로 사람의 판정을 받는다.

| 버튼 | 기록 | 지표 |
|---|---|---|
| ✅ 진단 맞음 / ❌ 진단 틀림 | `diagnosis_correct` = 1 / 0 (다시 눌러 바꿀 수 있음) | 진단 정확도 |
| 🛠 제안대로 조치했음 | `action_taken_at` (사용자가 직접 조치) | 조치 건수 |
| (자동) 조치 후 5분 | 모니터링 루프가 지표를 다시 재서 `post_check_value` 기록 + 결과 알림 | 조치 후 회복률 |

- `/stats`: 진단 정확도(사용자 판정), 조치 후 회복률, 진단 비용(1건 평균·누적)
- 인시던트마다 API 호출 수와 입력/출력 토큰을 저장한다 (`api_calls`, `input_tokens`, `output_tokens`). 진단이 실패해도 이미 쓴 토큰은 기록한다. 비용 단가는 `.env`의 `PRICE_*_PER_MTOK`
- **API 비용은 인시던트가 열릴 때의 AI 진단에서만 발생한다.** 측정, 기준선 기록, 사후 검증, 텔레그램 알림·봇은 Claude API를 쓰지 않는다
- 조치 후 "회복됨"은 평소 오르내림일 수도 있다 (개발 PC 여유 메모리는 평소 8.5~10.7% 사이를 오감). 조치 효과 판정은 기준선 변동 폭과 비교해야 한다 → Phase 3.5
- 봇은 `.env`의 `TELEGRAM_CHAT_ID` 채팅에서 온 버튼·명령만 처리한다.

## 아키텍처

```
[Linux 서버(메인) / Windows(서브) 백그라운드 프로세스]
   ① 어댑터로 주기적 지표 수집 (CPU/메모리/디스크/프로세스 top N)
        ↓
   ② 가벼운 트리거 (임계값 초과 or 급등)
        ↓
   ③ AI 에이전트에 "진단해" 위임
        → AI가 도구를 스스로 골라 호출 (멀티스텝, OS 무관 동일 인터페이스)
        → 가설 → 검증 → 재가설 루프
        ↓
   ④ 텔레그램 알림 (진단 + 조치제안 + 승인버튼)
        ↓
   ⑤ 승인 시 조치 실행 (위험도별 게이팅)
        ↓
   ⑥ 사후 검증 (개선됐나?) → 진단 정확도 기록  ← 정량화
```

## 기술 스택

| 영역 | 선택 | 비고 |
|---|---|---|
| OS | Linux(메인) + Windows(서브) | Linux=EC2/VM/Docker, Windows=내 PC |
| 수집 | Python + psutil + 어댑터 | 공통 인터페이스, OS별 구현 분기 |
| LLM | Claude API | Function Calling(Tool Use) |
| 저장 | SQLite | 인시던트 이력 + 정확도 기록 |
| 알림/승인 | 텔레그램 봇 | inline keyboard 승인 버튼 |
| 대시보드 | (Phase 4) Streamlit | 정량 지표 시각화 |

## 프로젝트 구조

```
diag-agent/
├── .venv/                      Python 3.10 가상환경
├── .env.example                API 키·임계값 템플릿
├── requirements.txt
├── data/                        SQLite DB 저장 위치
├── src/
│   ├── config.py                환경변수·임계값·DB경로·OS 판별
│   ├── main.py                  모니터링 루프 (연속 초과 → 인시던트 → 진단 → 저장, 회복 시 resolve / --observe-only)
│   ├── baseline.py              기준선 리포트 (측정값 분포 → 임계값 근거)
│   ├── collectors/
│   │   ├── base.py              SystemCollector 인터페이스 + PsutilCollector 공통 구현
│   │   ├── linux_collector.py   systemctl/journalctl
│   │   └── windows_collector.py Windows 서비스
│   ├── storage/
│   │   ├── schema.sql           incidents 테이블
│   │   └── db.py
│   ├── agent/
│   │   ├── tools.py             Claude tool 정의 + dispatcher
│   │   └── agent_loop.py        멀티스텝 진단 루프 (tool_use 반복, 구조화 출력, 토큰 사용량 집계)
│   └── bot/
│       ├── messages.py          알림 문구·버튼·피드백 처리·통계 (텔레그램과 분리)
│       ├── notify.py            모니터링 루프에서 메시지 전송
│       └── telegram_bot.py      버튼 응답, /start, /stats
└── tests/
    ├── test_collectors.py       실제 수집값 + systemctl 출력 파싱
    ├── test_tools.py            도구 정의 ↔ dispatcher 일치
    ├── test_agent.py            가짜 Claude 클라이언트로 루프 검증
    └── test_monitor.py          임시 DB로 인시던트 수명주기 검증
```

## 시작하기

```bash
cp .env.example .env
# .env에 ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN 채우기

./.venv/Scripts/python.exe -m src.main                 # 모니터링 루프 (임계값 초과 시 AI 진단)
./.venv/Scripts/python.exe -m src.main --observe-only  # 기준선 수집: 측정값만 기록, 진단·API 호출 없음
./.venv/Scripts/python.exe -m src.baseline             # 기준선 리포트: 평소 분포와 임계값 참고값
./.venv/Scripts/python.exe -m src.bot.telegram_bot      # 텔레그램 봇
./.venv/Scripts/python.exe -m pytest                   # 테스트
```

### 텔레그램 연결하기

1. 텔레그램에서 **@BotFather** → `/newbot` → 봇 이름을 정하면 토큰이 나온다. `.env`의 `TELEGRAM_BOT_TOKEN`에 넣는다.
2. `python -m src.bot.telegram_bot`을 실행하고, 만든 봇에게 `/start`를 보내면 채팅 ID를 알려준다. `.env`의 `TELEGRAM_CHAT_ID`에 넣고 봇을 다시 실행한다.
3. 모니터링 루프(`python -m src.main`)와 봇을 **각각 다른 터미널에서** 실행한다. 루프는 알림을 보내고, 봇은 버튼을 처리한다.

### 기준선으로 임계값 정하기

1. 평소처럼 PC를 쓰면서 `--observe-only`로 며칠 측정값을 쌓는다 (30초마다 `metric_samples` 테이블에 기록).
2. `python -m src.baseline`으로 지표별 분포(p1~p99)와 "지금 기준이면 몇 %가 초과했는지"를 본다.
3. 리포트의 참고값(평소 분포의 바깥쪽 1%/5%)을 보고 `.env`의 `*_OPEN` / `*_CLOSE`를 조정한다.

## 정량 지표 (AI 활용도 증명 KPI)

| 지표 | 의미 |
|---|---|
| 진단 정확도 % | 조치 후 실제 개선된 비율 (핵심 KPI) |
| 평균 진단 스텝 수 | 에이전트가 몇 번 도구 호출했나 |
| 첫 가설 적중률 | 첫 진단이 맞은 비율 |
| 복구시간 단축 | 수동 대비 감소폭 (분) |
| 자동 처리 비율 | 승인 없이 처리된 저위험 조치 % |
| 재발 패턴 탐지율 | 과거 이력 참조로 잡은 재발 건 |

## 로드맵

- [x] **Phase 1 — 모니터링 뼈대**: psutil 수집, 임계값 감지, SQLite 인시던트 스키마
- [x] **Phase 2 — 진단 에이전트** ★핵심: Function Calling 루프로 AI 자율 진단
  - 실측 1회 (Windows, 메모리 91%): 도구 4회 호출, 29.5초, 약 $0.035 (claude-sonnet-5)
  - 남은 것: Linux 실환경 검증, `main.py` 루프 전체 실측, 앱별 메모리 합계·스왑 정보 도구, 임계값 기준 재설계
- [ ] **Phase 3 — 텔레그램 + 정확도 추적** ★정량화: 승인 게이팅, 사후 검증 루프
  - 구현 완료: 진단 알림, 맞음/틀림 피드백, "제안대로 조치했음" 후 사후 검증, `/stats`
  - 실제 텔레그램 검증 완료 (2026-12-03): 실측 진단 → 알림 → 버튼 → 사후 검증
  - 진단 비용 기록 (토큰 사용량 → `/stats` 평균·누적 비용)
- [ ] **Phase 3.5 — 평가 계층** ★★진짜 차별점: 3계층 평가(최종답변·궤적·컴포넌트), 트레이싱, 골든 데이터셋
- [ ] **Phase 4 — 고도화 + 대시보드**: RAG-lite 재발 탐지, LLM-as-a-Judge, Streamlit 대시보드

## 설계 원칙

- **측정 먼저, 기능 나중** — 정확도 추적이 축, 기능은 그 숫자를 올리는 수단
- **조치는 반드시 승인 게이트** — 고위험 조치는 사람 확인 필수
- **검증 AI(LLM-as-a-Judge)는 3단계 이후** — 진단·측정 판이 깔린 뒤 도입
