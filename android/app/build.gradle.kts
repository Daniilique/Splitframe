plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.splitframe"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.splitframe"
        minSdk = 26
        targetSdk = 36
        // Set by the release workflow from the git tag (v1.2.3 -> 1.2.3 / 10203); local builds use the defaults.
        versionCode = (findProperty("appVersionCode") as String?)?.toInt() ?: 1
        versionName = (findProperty("appVersionName") as String?) ?: "0.1-dev"
    }

    // The release key is secret: the release workflow passes it in these environment variables (from the
    // repository's secrets). Without them, release builds are signed with the debug key instead.
    val releaseKeystore = System.getenv("UD_RELEASE_KEYSTORE")?.takeIf { it.isNotBlank() }

    signingConfigs {
        // A project-wide debug key (committed on purpose; it isn't a secret), so debug and local builds
        // made on any machine can be installed over each other.
        getByName("debug") {
            storeFile = file("debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
        if (releaseKeystore != null) {
            create("release") {
                storeFile = file(releaseKeystore)
                storePassword = System.getenv("UD_RELEASE_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("UD_RELEASE_KEY_ALIAS")
                keyPassword = System.getenv("UD_RELEASE_KEYSTORE_PASSWORD")
            }
        }
    }

    lint {
        disable += "UseKtx" // suggests AndroidX helpers, which the app doesn't use
    }

    // Tells Android 13 and later which languages there are, so each can be chosen in the app's Android settings.
    androidResources {
        generateLocaleConfig = true
    }

    buildFeatures {
        buildConfig = true
    }

    // Where the app is distributed. Same package and key, so one can be installed over the other.
    flavorDimensions += "store"
    productFlavors {
        // GitHub releases and the PC's own copy: offers updates from the PC.
        create("github") {
            dimension = "store"
            buildConfigField("boolean", "SELF_UPDATE", "true")
        }
        // Google Play: updates come only from Play (its policy forbids apps updating themselves).
        create("play") {
            dimension = "store"
            buildConfigField("boolean", "SELF_UPDATE", "false")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName(if (releaseKeystore != null) "release" else "debug")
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

dependencies {
    // Google Play's payments, for the one-time purchase. Only in the play build: the github build has no libraries.
    "playImplementation"("com.android.billingclient:billing:9.2.1")
    testImplementation("junit:junit:4.13.2")
}
