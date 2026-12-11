import java.net.URI

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
}

// v1.3 development server: JARVIS_SERVER_URL from JARVIS-Android/.env (or local.properties, or the environment) becomes the app's DEFAULT
// server URL (BuildConfig.JARVIS_SERVER_URL). Settings › PC link › Server and the PC's address still win when set.
//   JARVIS_SERVER_URL=http://192.168.1.50:8787   the PC running JARVIS Server on your Wi-Fi (a phone's "localhost" is the phone itself!)
//   JARVIS_SERVER_URL=http://localhost:8787      only for the emulator (mapped to 10.0.2.2 automatically)
//   JARVIS_SERVER_URL=https://jarvis.example.com hosted
fun devValue(key: String): String {
    System.getenv(key)?.takeIf { it.isNotBlank() }?.let { return it.trim() }
    for (name in listOf(".env", ".env.local", ".env.development", "local.properties")) {
        val f = rootProject.file(name)
        if (!f.isFile) continue
        f.readLines().map { it.trim() }.filter { !it.startsWith("#") && it.contains("=") }.forEach { line ->
            val k = line.substringBefore("=").trim(); val v = line.substringAfter("=").trim().trim('"', '\'')
            if (k == key || k == key.lowercase().replace('_', '.')) return v
        }
    }
    return ""
}

android {
    namespace = "com.jarvis.assistant"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.jarvis.assistant"
        // Android 10 (API 29): ROLE_ASSISTANT, microphone foreground-service type, scoped storage (MediaStore Documents/JARVIS
        // without a storage permission), DisplayCutout, dark theme. Covers ~97% of active devices.
        minSdk = 29
        // Android 16 (API 36): current Google Play target requirement. Edge-to-edge and predictive back are handled in BaseActivity.
        targetSdk = 36
        versionCode = 11
        versionName = "1.4.2"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "JARVIS_SERVER_URL", "\"" + devValue("JARVIS_SERVER_URL").replace("\"", "") + "\"")
        buildConfigField("String", "JARVIS_REPORT_TOKEN", "\"" + devValue("JARVIS_REPORT_TOKEN").replace("\"", "") + "\"")
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        buildConfig = true
    }

    lint {
        abortOnError = false
    }

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}")
        jniLibs.useLegacyPackaging = false
    }

    // One APK per processor type keeps each download small (the voice engine is ~10 MB of native code per ABI) + a universal APK for sideloading.
    splits {
        abi {
            isEnable = true
            reset()
            include("arm64-v8a", "armeabi-v7a", "x86_64")
            isUniversalApk = true
        }
    }

    sourceSets["main"].jniLibs.srcDir(layout.buildDirectory.dir("sherpa/jniLibs"))
}

// ---- Jarvis' voice engine: sherpa-onnx native libraries, fetched from the official release at build time (not kept in git).
// v1.13.x is the last line that includes the espeak-ng phonemizer the Piper voices need (2.x dropped it).
val sherpaVersion = "1.13.8"
val fetchSherpaLibs by tasks.registering {
    val out = layout.buildDirectory.dir("sherpa")
    outputs.dir(out)
    doLast {
        val dir = out.get().asFile
        val marker = File(dir, "jniLibs/arm64-v8a/libsherpa-onnx-jni.so")
        if (marker.exists()) return@doLast
        dir.mkdirs()
        val archive = File(dir, "sherpa-onnx-v$sherpaVersion-android.tar.bz2")
        if (!archive.exists()) {
            val url = URI("https://github.com/k2-fsa/sherpa-onnx/releases/download/v$sherpaVersion/sherpa-onnx-v$sherpaVersion-android.tar.bz2").toURL()
            url.openStream().use { input -> archive.outputStream().use { input.copyTo(it) } }
        }
        project.copy {
            from(project.tarTree(project.resources.bzip2(archive)))
            into(dir)
            include("jniLibs/arm64-v8a/**", "jniLibs/armeabi-v7a/**", "jniLibs/x86_64/**")
            exclude("**/README.md")
        }
    }
}
tasks.named("preBuild") { dependsOn(fetchSherpaLibs) }

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(project(":core"))
    implementation(libs.kotlinx.coroutines.android)
    // The wake word, offline speech recognition and the Jarvis voice run on sherpa-onnx (C++; native libraries: see fetchSherpaLibs above;
    // Kotlin bindings vendored in src/main/kotlin/com/k2fsa/sherpa/onnx). sherpa-onnx ships its own libonnxruntime.so, so no separate ONNX Runtime
    // dependency is needed (the old openWakeWord engine that used one was removed in v1.0).

    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.ext.junit)
}
