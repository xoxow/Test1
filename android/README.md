# Candle Lab (안드로이드)

Backtest Lab 화면(`lab/app.html`)을 감싼 안드로이드 앱이다.

## 구조

```
코드 수정 → main에 push
  → GitHub Actions (.github/workflows/android.yml): 화면 파일 준비 → APK 빌드·서명
  → GitHub 릴리스 app-v1.N 에 candlelab-1.N.apk
  → 폰의 Obtainium이 새 릴리스 감지 → 설치

매일 데이터 수집 (.github/workflows/collect-data.yml)
  → lab-data.js 등 데이터 묶음을 압축해 릴리스 lab-data(사전 릴리스)에 덮어씀
  → 앱이 실행·복귀할 때 받아 감 (앱 재설치 없음)
```

- **앱 코드**(화면, 기능)가 바뀔 때만 APK를 새로 만든다. 경로 `android/**`, `lab/app.html`이 바뀐 push에만 빌드가 돈다.
- **데이터**는 앱이 스스로 받는다. 먼저 목록(`lab-manifest.json`)을 받아 버전이 바뀌었을 때만 약 3.6MB를 받는다. 압축을 푼 내용의 SHA-256이 목록과 맞을 때만 교체하고, 맞지 않으면 버린 뒤 전에 받은 데이터를 계속 쓴다.
- 화면을 연 채로 새 데이터를 받으면 위쪽 파란 막대가 뜬다. 누르면 새로고침된다.
- 차트 라이브러리는 APK 안에 들어 있다. 한 번 데이터를 받아 두면 오프라인에서도 열린다(글꼴만 기본 글꼴로 바뀜).
- 뉴스 링크는 브라우저로 열린다.

## 처음 한 번 할 일

### 1. 서명 키를 GitHub에 등록

Android는 처음 설치한 앱과 **같은 키로 서명된 APK만** 업데이트로 받아들인다. 그래서 키 하나를 만들어 저장소 비밀값(Secrets)에 넣어 두고, 빌드는 매번 그 키로 서명한다.

저장소 → Settings → Secrets and variables → Actions → New repository secret에서 아래 네 개를 만든다.

| 이름 | 값 |
|---|---|
| `ANDROID_KEYSTORE_B64` | 키 파일(`.jks`)을 base64로 바꾼 문자열 |
| `ANDROID_KEYSTORE_PASSWORD` | 키 비밀번호 |
| `ANDROID_KEY_PASSWORD` | 키 비밀번호(위와 같음) |
| `ANDROID_KEY_ALIAS` | `candlelab` |

키를 직접 만들려면(Java가 깔린 컴퓨터에서):

```
keytool -genkeypair -keystore candlelab-release.jks -storetype PKCS12 -alias candlelab \
  -keyalg RSA -keysize 4096 -validity 36500 -dname "CN=Candle Lab"
base64 -w0 candlelab-release.jks      # macOS: base64 -i candlelab-release.jks
```

**키 파일과 비밀번호를 잃어버리면** 앱을 지우고 새로 설치해야 한다(앱 안 설정도 사라진다). 비밀번호 관리자 같은 안전한 곳에 백업해 둔다. 저장소에 커밋하지 않는다.

비밀값이 없으면 main 빌드는 실패하고, 다른 브랜치 빌드는 서명 없이 빌드가 되는지만 확인한다(설치 불가).

### 2. 폰에 Obtainium 설치

1. [Obtainium 릴리스](https://github.com/ImranR98/Obtainium/releases)에서 APK를 받아 설치한다. 브라우저에 "출처를 알 수 없는 앱 설치" 권한을 한 번 허용해야 한다.
2. Obtainium → 앱 추가 → 주소에 `https://github.com/xoxow/Test1` 입력.
3. 설정에서 다음을 확인한다.
   - **사전 릴리스 포함: 끔.** 데이터 묶음 릴리스 `lab-data`는 사전 릴리스라서 이것으로 걸러진다.
   - APK 파일 필터(선택): `candlelab-.*\.apk`
4. 추가 → 설치. Obtainium에 "출처를 알 수 없는 앱 설치" 권한을 한 번 허용한다.

이후에는 Obtainium이 주기적으로 새 릴리스를 확인해 알림을 띄우고, 누르면 설치된다. Android 12 이상에서는 Obtainium 설정의 백그라운드 업데이트로 확인 없이 설치되기도 한다. 이 동작은 기종과 Android 버전에 따라 다르다.

## 버전 번호

`versionCode`는 Actions 실행 번호(`github.run_number`)다. 업데이트로 인식되려면 매번 커져야 하는데, 실행 번호는 줄지 않으므로 자동으로 맞는다. 화면에 보이는 이름은 `1.N`이다.

## 직접 빌드할 때

```
python3 android/prepare_assets.py      # lab/app.html → android/app/src/main/assets/
cd android && gradle assembleRelease   # Android SDK, JDK 17, Gradle 8.9+ 필요
```

`android/app/src/main/assets/`는 빌드 때 만드는 파일이라 저장소에 넣지 않는다.
