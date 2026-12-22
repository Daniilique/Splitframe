plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.ultradisplay"
    compileSdk = 35

    defaultConfig {
        applicationId = "dev.ultradisplay"
        minSdk = 26
        targetSdk = 35
        // Set by the release workflow from the git tag (v1.2.3 -> 1.2.3 / 10203); local builds use the defaults.
        versionCode = (findProperty("appVersionCode") as String?)?.toInt() ?: 1
        versionName = (findProperty("appVersionName") as String?) ?: "0.1-dev"
    }

    signingConfigs {
        // A project-wide debug key (committed on purpose; it isn't a secret), so APKs built on any
        // machine or in CI have the same signature and can be installed over each other.
        getByName("debug") {
            storeFile = file("debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Personal use: sign release builds with the debug key so they install directly.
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
}
