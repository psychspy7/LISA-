package com.kittycorp.lisa

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.webkit.WebViewAssetLoader
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {
    private lateinit var webView: WebView
    private var pendingWebPermission: PermissionRequest? = null
    private var pendingInstallApk: File? = null
    private val updateExecutor = Executors.newSingleThreadExecutor()

    private val micPermissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            val req = pendingWebPermission
            pendingWebPermission = null
            if (req != null) {
                if (granted) req.grant(req.resources) else req.deny()
            }
        }

    private fun isTrustedGitHubUrl(rawUrl: String): Boolean {
        return try {
            val uri = Uri.parse(rawUrl.trim())
            val scheme = (uri.scheme ?: "").lowercase()
            val host = (uri.host ?: "").lowercase()
            scheme == "https" && (
                host == "github.com" ||
                    host == "api.github.com" ||
                    host.endsWith(".githubusercontent.com")
            )
        } catch (_: Exception) {
            false
        }
    }

    private fun emitUpdateProgress(state: String, percent: Int, message: String) {
        val payload = JSONObject()
            .put("state", state)
            .put("percent", percent)
            .put("message", message)
            .toString()
        runOnUiThread {
            if (::webView.isInitialized) {
                webView.evaluateJavascript(
                    "if (window.LisaUI && window.LisaUI._onAndroidUpdateProgress) window.LisaUI._onAndroidUpdateProgress($payload);",
                    null,
                )
            }
        }
    }

    private fun launchApkInstaller(apkFile: File) {
        if (!apkFile.exists()) {
            emitUpdateProgress("error", 0, "Downloaded APK file missing.")
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !packageManager.canRequestPackageInstalls()) {
            pendingInstallApk = apkFile
            emitUpdateProgress("permission", 100, "Allow 'Install unknown apps' to finish LISA update.")
            val permIntent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:$packageName"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(permIntent)
            return
        }
        pendingInstallApk = null
        val contentUri = FileProvider.getUriForFile(this, "${packageName}.fileprovider", apkFile)
        val installIntent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(contentUri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        emitUpdateProgress("ready", 100, "Installer opened — tap Update to finish.")
        startActivity(installIntent)
    }

    private fun downloadAndInstallApk(apkUrl: String, expectedSha256: String) {
        if (!isTrustedGitHubUrl(apkUrl)) {
            emitUpdateProgress("error", 0, "Untrusted APK download URL blocked.")
            return
        }
        updateExecutor.execute {
            val updatesDir = File(cacheDir, "updates").apply { mkdirs() }
            val tempApk = File(updatesDir, "lisa-update.apk.part")
            val finalApk = File(updatesDir, "lisa-update.apk")
            try {
                emitUpdateProgress("downloading", 2, "Connecting to GitHub Release...")
                var curUrl = apkUrl
                var conn: HttpURLConnection? = null
                for (hop in 0..5) {
                    if (!isTrustedGitHubUrl(curUrl)) {
                        throw SecurityException("Redirected to untrusted host.")
                    }
                    val c = (URL(curUrl).openConnection() as HttpURLConnection).apply {
                        instanceFollowRedirects = false
                        connectTimeout = 15000
                        readTimeout = 30000
                        setRequestProperty("User-Agent", "LISA-Android-Updater/1.0.2")
                    }
                    val code = c.responseCode
                    if (code in 300..399) {
                        val loc = c.getHeaderField("Location") ?: break
                        c.disconnect()
                        curUrl = URL(URL(curUrl), loc).toString()
                        continue
                    }
                    conn = c
                    break
                }
                val activeConn = conn ?: throw IllegalStateException("Too many redirects.")
                if (activeConn.responseCode !in 200..299) {
                    throw IllegalStateException("Download failed (HTTP ${activeConn.responseCode})")
                }

                val totalBytes = activeConn.contentLengthLong
                val digest = MessageDigest.getInstance("SHA-256")
                val buf = ByteArray(16384)
                var downloaded = 0L
                var lastPct = -1

                activeConn.inputStream.use { input ->
                    FileOutputStream(tempApk).use { out ->
                        while (true) {
                            val read = input.read(buf)
                            if (read <= 0) break
                            out.write(buf, 0, read)
                            digest.update(buf, 0, read)
                            downloaded += read
                            if (totalBytes > 0) {
                                val pct = ((downloaded * 100L) / totalBytes).toInt().coerceIn(0, 99)
                                if (pct != lastPct && (pct % 5 == 0 || pct >= 98)) {
                                    lastPct = pct
                                    emitUpdateProgress("downloading", pct, "Downloading LISA update ($pct%)...")
                                }
                            }
                        }
                    }
                }
                activeConn.disconnect()

                val actualSha = digest.digest().joinToString("") { "%02x".format(it) }
                val cleanExpected = expectedSha256.trim().lowercase()
                if (cleanExpected.isNotEmpty() && cleanExpected != actualSha) {
                    tempApk.delete()
                    throw SecurityException("APK SHA-256 verification failed.")
                }

                if (finalApk.exists()) finalApk.delete()
                if (!tempApk.renameTo(finalApk)) {
                    tempApk.copyTo(finalApk, overwrite = true)
                    tempApk.delete()
                }
                runOnUiThread { launchApkInstaller(finalApk) }
            } catch (exc: Exception) {
                tempApk.delete()
                emitUpdateProgress("error", 0, exc.message ?: "APK update failed.")
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.parseColor("#08060A")
        window.navigationBarColor = Color.parseColor("#08060A")

        val assetLoader = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this))
            .build()

        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#08060A"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            settings.allowFileAccess = false
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE

            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(
                    view: WebView,
                    request: WebResourceRequest,
                ): WebResourceResponse? = assetLoader.shouldInterceptRequest(request.url)

                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val uri = request.url
                    if (uri.host == "appassets.androidplatform.net") return false
                    if (uri.scheme == "https" || uri.scheme == "http") {
                        startActivity(Intent(Intent.ACTION_VIEW, uri))
                        return true
                    }
                    return true
                }
            }

            setDownloadListener { url, _, _, _, _ ->
                if (url.lowercase().endsWith(".apk") && isTrustedGitHubUrl(url)) {
                    downloadAndInstallApk(url, "")
                } else if (url.startsWith("https://")) {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                }
            }

            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest) {
                    val wantsMic = request.resources.contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
                    if (!wantsMic) {
                        request.deny()
                        return
                    }
                    val hasMic = ContextCompat.checkSelfPermission(
                        this@MainActivity,
                        Manifest.permission.RECORD_AUDIO,
                    ) == PackageManager.PERMISSION_GRANTED
                    if (hasMic) {
                        request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                    } else {
                        pendingWebPermission = request
                        micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                    }
                }
            }

            addJavascriptInterface(
                object {
                    @JavascriptInterface
                    fun getPlatform(): String = "android"

                    @JavascriptInterface
                    fun getApplicationId(): String = packageName

                    @JavascriptInterface
                    fun getAppVersion(): String {
                        return try {
                            packageManager.getPackageInfo(packageName, 0).versionName ?: "1.0.2"
                        } catch (_: Exception) {
                            "1.0.2"
                        }
                    }

                    @JavascriptInterface
                    fun startApkUpdate(apkUrl: String, expectedSha256: String) {
                        downloadAndInstallApk(apkUrl, expectedSha256)
                    }

                    @JavascriptInterface
                    fun openExternalUrl(url: String) {
                        if (url.startsWith("https://")) {
                            runOnUiThread {
                                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                            }
                        }
                    }

                    @JavascriptInterface
                    fun closeApp() {
                        runOnUiThread { finishAffinity() }
                    }
                },
                "LisaAndroid",
            )
        }

        setContentView(webView)
        webView.loadUrl("https://appassets.androidplatform.net/assets/web/index.html")
    }

    override fun onResume() {
        super.onResume()
        val apk = pendingInstallApk
        if (apk != null && (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || packageManager.canRequestPackageInstalls())) {
            launchApkInstaller(apk)
        }
    }

    override fun onDestroy() {
        updateExecutor.shutdownNow()
        webView.destroy()
        super.onDestroy()
    }
}
