// 버전 번호와 서명 정보는 GitHub Actions가 환경 변수로 넣는다(.github/workflows/android.yml).
plugins {
    id("com.android.application")
}

val keystore: String? = System.getenv("KEYSTORE_FILE")

android {
    namespace = "io.github.xoxow.candlelab"
    compileSdk = 35

    defaultConfig {
        applicationId = "io.github.xoxow.candlelab"
        minSdk = 26
        targetSdk = 35
        // 업데이트로 인식되려면 매번 커져야 한다 → Actions 실행 번호를 쓴다
        versionCode = (System.getenv("VERSION_CODE") ?: "1").toInt()
        versionName = System.getenv("VERSION_NAME") ?: "dev"
    }

    signingConfigs {
        create("release") {
            if (keystore != null) {
                storeFile = file(keystore)
                storePassword = System.getenv("KEYSTORE_PASSWORD")
                keyAlias = System.getenv("KEY_ALIAS")
                keyPassword = System.getenv("KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (keystore != null) signingConfig = signingConfigs.getByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.webkit:webkit:1.12.1")
}
