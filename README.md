# iPad Link

Windows PC의 키보드·마우스 하나로 PC와 iPad를 오가며 쓰는 프로그램입니다.
PC가 블루투스 키보드·마우스(BLE HID)처럼 동작하므로 iPad에는 설치할 것이 없습니다.

## 주요 기능

1. 지정한 키·마우스 버튼 또는 화면 끝 이동으로 **PC ↔ iPad 조작 전환**
2. iPad에서 **키보드·마우스 입력** 사용 (클릭, 스크롤, 단축키, 한/영 전환)
3. 프로그램에서 **연동 켜기/끄기, 전환 키 변경, iPad 위치, 자동 실행** 설정

## 기존 프로그램과의 차이

- **한/영 처리:** iPad의 하드웨어 키보드 언어가 바뀌지 않는 문제를 우회해, 오른쪽 Alt로 한/영을 바꿔 입력합니다.
- 화면 끝 전환과 블루투스만으로 연결하는 방식은 [Win2Pad](https://github.com/MalvioApps/Win2Pad) 같은 기존 프로그램에도 있습니다.
- 다른 프로그램의 한글 입력 동작은 직접 비교해 보지 않았습니다.

## 설치

1. [iPadLinkSetup.exe](iPadLinkSetup.exe)를 내려받아 실행합니다.
2. "Windows의 PC 보호" 창이 뜨면 **추가 정보 → 실행**을 누릅니다. (서명이 없는 프로그램입니다)
3. 설치 후 바탕화면의 **iPad Link** 아이콘으로 실행합니다.
4. iPad의 **설정 → Bluetooth**에서 PC를 선택해 페어링합니다.

## 사용

- 전환: 기본 `F8` (프로그램에서 마우스 버튼이나 다른 키로 변경 가능)
- iPad 위치: 프로그램 위쪽 그림에서 iPad를 끌어 PC의 상하좌우 원하는 변과 위치에 놓기
- 화면 끝으로 넘어가기: 마우스를 iPad가 놓인 가장자리로 이동, 돌아올 때는 PC 쪽으로 밀기
- 비상 복귀: `Ctrl + Alt + ←`
- 한/영: 지정한 키(기본: 한/영, 오른쪽 Alt)

## 필요 환경과 한계

- 64비트 Windows, BLE peripheral 역할을 지원하는 블루투스
- iPad는 커서 위치를 알려주지 않아, 가장자리 복귀 지점은 마우스 이동량으로 추정합니다.
- 한/영 처리는 특정 iPad에서 확인한 동작(영어 입력 시 Option 사용)에 맞춰져 있어 기기에 따라 다를 수 있습니다.

## 소스에서 실행

Python 3.12 이상에서:

```
py -m pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Devices.Bluetooth winrt-Windows.Devices.Bluetooth.GenericAttributeProfile winrt-Windows.Storage.Streams
py iPadLink.pyw
```
