plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.redzone.agent"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.redzone.agent"
        minSdk = 25          // Fire OS 6 (Android 7.1) and up; Vega OS sticks can't run Android apps
        targetSdk = 30       // Fire OS 8 is Android 11
        versionCode = 7
        versionName = "0.7.0"
        // Your RedZone cloud server, e.g. ./gradlew assembleRelease -PrzCloudUrl=https://redzone.example.com
        // Empty = home mode only (the brain on your Mac talks to the TV over Wi-Fi).
        buildConfigField("String", "CLOUD_URL", "\"" + (project.findProperty("rzCloudUrl") ?: "") + "\"")
    }
    signingConfigs {
        // One shared test key, so a build from GitHub installs over a build from any other machine
        // (Android refuses an update signed with a different key). Not secret, not for an app store.
        getByName("debug") {
            storeFile = file("pulse-test.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }
    buildFeatures {
        buildConfig = true
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Sideloaded with your own debug key; see android/README.md.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    lint {
        // Sideloaded onto your own stick, not published on Google Play; the setup screen is English-only.
        disable += setOf("ExpiredTargetSdkVersion", "SetTextI18n")
        abortOnError = true
    }
    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("com.squareup.okhttp3:okhttp:4.12.0")   // WebSocket to the cloud server
    implementation("com.google.zxing:core:3.5.3")          // the QR code on the TV's first screen
    // The clip box: plays a highlight (mp4 or HLS) in Pulse's own overlay window. 1.4.x still builds on SDK 34.
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-exoplayer-hls:1.4.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")   // the real org.json for JVM unit tests (Android's is a stub)
}
