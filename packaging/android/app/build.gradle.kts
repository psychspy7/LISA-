plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.kittycorp.lisa"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.kittycorp.lisa"
        minSdk = 26
        targetSdk = 35
        versionCode = providers.gradleProperty("lisaVersionCode").orElse("3").get().toInt()
        versionName = providers.gradleProperty("lisaVersionName").orElse("1.0.2").get()
    }

    val ksPath = System.getenv("LISA_KEYSTORE_PATH") ?: ""
    val ksPass = System.getenv("LISA_KEYSTORE_PASSWORD") ?: ""
    val ksAlias = System.getenv("LISA_KEY_ALIAS") ?: ""
    val ksKeyPass = System.getenv("LISA_KEY_PASSWORD") ?: ksPass
    val hasReleaseKeystore = ksPath.isNotBlank() && file(ksPath).exists() && ksPass.isNotBlank() && ksAlias.isNotBlank()

    signingConfigs {
        if (hasReleaseKeystore) {
            create("release") {
                storeFile = file(ksPath)
                storePassword = ksPass
                keyAlias = ksAlias
                keyPassword = ksKeyPass
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Always sign release APK so direct downloads install cleanly on Android devices
            signingConfig = if (hasReleaseKeystore) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
        debug {
            applicationIdSuffix = ".debug"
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
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.webkit:webkit:1.12.1")
}
