# Intercom AI Hub — Clear-Com LQ-R4W8 ↔ LAON 통합 AI 인터콤 서버

Mac(Apple Silicon M4 48GB)에서 메인 서버를 실행하고, 동일 네트워크의 **Windows PC·iPad·스마트폰 웹 브라우저 및 OBS/멀티뷰어**에서 실시간 다채널 자막·번역·협업·쇼 컨트롤을 사용할 수 있는 통합 시스템입니다.

## 주요 기능
- **8/8 (16채널, 설정에서 최대 32채널 확장)**: 해외 Clear-Com LQ-R4W8 RX 8채널 + 국내 LAON TX 8채널 분리 매핑, 실시간 오디오 미터, DSP(인터콤 대역필터 / Speech+Music), 동시 발화 감지, 4-Wire 크로스토크 중복 억제
- **M4 48GB 내장 AI (API 키 불필요) + 온라인 하이브리드**:
  - 내장 STT: `mlx-whisper` (`whisper-large-v3-turbo`)
  - 내장 번역: `mlx-lm` (`Qwen2.5-3B/7B-Instruct-4bit`)
  - 선택적 온라인 하이브리드: Deepgram / OpenAI / Gemini / DeepL 키 입력 시 온라인 우선 → 장애 시 M4 로컬 자동 폴백
- **SHOWCOMM 기능**: 2-Pass Draft→Final 실시간 자막, 타임라인/컬럼 뷰, Show-Term 용어 교정 사전, 무설치 LAN 웹 뷰어(뷰어별 언어/채널 필터), Crew Chat, CALL 화면 적색 점멸 + Ack 추적, 1:1 대면 대화 모드, 크래시 세션 자동 복구, RAM Instant Replay(원음 다시 듣기)
- **ProdCom 기능**: 채널 Groups, 채널 타임라인 직접 텍스트 입력, 키워드/정규식 자동화 & 이모지 치환, 양방향 OSC(DiGiCo / QLab / Bitfocus Companion), CoreMIDI 입출력
- **방송 확장 기능**: `Standby → Ready → GO → HOLD` 상단 큐 HUD, OBS/vMix 투명 오버레이(`/overlay`), Bitfocus Companion HTTP API, `.txt`/`.srt`/`.csv`/`.json` 내보내기

## 실행 방법
### 1. macOS 네이티브 앱 실행 (권장 — 터미널 창 없음)
Finder에서 **`Intercom AI Hub.app`**을 **더블클릭**하세요. (Dock에 끌어다 놓거나 바탕화면으로 복사해 실행해도 됩니다.)
- 백그라운드 서버가 자동 실행되고 전용 데스크톱 앱 창이 바로 열립니다.
- 상단 macOS 메뉴바(`🎙️ HUB`)에서 **Windows 접속 주소 복사**, **투명 플로팅 오버레이 창(Always on Top)** 토글, **종료**를 바로 제어할 수 있습니다.
- 앱을 종료하면 백그라운드 서버도 함께 깔끔하게 종료됩니다.

### 2. Windows PC / 멀티뷰어 접속
Mac에서 `Intercom AI Hub.app`이 실행 중인 상태에서:
- **Windows PC 브라우저 (같은 네트워크)**: `http://<Mac-LAN-IP>:8765`
- **Windows OBS / 멀티뷰어 투명 오버레이**: `http://<Mac-LAN-IP>:8765/overlay?lang=ko&mode=trans_first&lines=4&font=26`
