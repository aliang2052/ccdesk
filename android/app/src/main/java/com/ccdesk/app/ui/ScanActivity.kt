package com.ccdesk.app.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.ImageButton
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import com.ccdesk.app.R
import com.ccdesk.app.tunnel.PairingLinkParser
import com.ccdesk.app.tunnel.PairingParseResult
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.util.EnumMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class ScanActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_RAW_LINK = "extra_raw_link"
        const val EXTRA_FALLBACK_PASTE = "extra_fallback_paste"
    }

    private lateinit var previewView: PreviewView
    private lateinit var permissionPanel: View
    private lateinit var permissionHintText: TextView
    private lateinit var permissionActionBtn: Button
    private lateinit var torchBtn: ImageButton
    private lateinit var statusBanner: TextView

    private val cameraExecutor: ExecutorService = Executors.newSingleThreadExecutor()
    private val handledResult = AtomicBoolean(false)

    private var camera: Camera? = null
    private var torchEnabled = false
    private var lastInvalidMsgAt = 0L
    private var cameraPermissionDeniedPermanently = false

    private val qrHints: Map<DecodeHintType, Any> = EnumMap<DecodeHintType, Any>(DecodeHintType::class.java).apply {
        put(DecodeHintType.POSSIBLE_FORMATS, listOf(BarcodeFormat.QR_CODE))
        put(DecodeHintType.TRY_HARDER, true)
    }

    private val requestCameraPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            permissionPanel.visibility = View.GONE
            startCamera()
        } else {
            cameraPermissionDeniedPermanently =
                !ActivityCompat.shouldShowRequestPermissionRationale(this, Manifest.permission.CAMERA)
            showPermissionDeniedUi()
        }
    }

    private val pickGalleryImage = registerForActivityResult(
        ActivityResultContracts.GetContent()
    ) { uri: Uri? ->
        if (uri != null) {
            decodeQrFromUri(uri)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            setRecentsScreenshotEnabled(false)
        }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContentView(R.layout.activity_scan)

        val scanRoot: View = findViewById(R.id.scan_root)
        scanRoot.filterTouchesWhenObscured = true

        previewView = findViewById(R.id.scan_preview)
        permissionPanel = findViewById(R.id.scan_permission_panel)
        permissionHintText = findViewById(R.id.scan_permission_hint)
        permissionActionBtn = findViewById(R.id.scan_permission_action)
        torchBtn = findViewById(R.id.scan_torch_btn)
        statusBanner = findViewById(R.id.scan_status_banner)

        val topBar: View = findViewById(R.id.scan_top_bar)
        val bottomBar: View = findViewById(R.id.scan_bottom_bar)
        ViewCompat.setOnApplyWindowInsetsListener(scanRoot) { _, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            topBar.setPadding(bars.left + dp(12), bars.top + dp(8), bars.right + dp(12), dp(8))
            bottomBar.setPadding(bars.left + dp(20), dp(16), bars.right + dp(20), bars.bottom + dp(24))
            insets
        }

        findViewById<ImageButton>(R.id.scan_back_btn).setOnClickListener { finish() }

        torchBtn.setOnClickListener {
            val cam = camera ?: return@setOnClickListener
            if (cam.cameraInfo.hasFlashUnit()) {
                torchEnabled = !torchEnabled
                cam.cameraControl.enableTorch(torchEnabled)
                torchBtn.isSelected = torchEnabled
                torchBtn.contentDescription = if (torchEnabled) "关闭手电筒" else "打开手电筒"
            }
        }

        findViewById<Button>(R.id.scan_gallery_btn).setOnClickListener {
            pickGalleryImage.launch("image/*")
        }

        findViewById<Button>(R.id.scan_paste_btn).setOnClickListener {
            val data = Intent().putExtra(EXTRA_FALLBACK_PASTE, true)
            setResult(RESULT_OK, data)
            finish()
        }

        findViewById<Button>(R.id.scan_permission_gallery_btn).setOnClickListener {
            pickGalleryImage.launch("image/*")
        }

        permissionActionBtn.setOnClickListener {
            if (cameraPermissionDeniedPermanently) {
                openAppSettings()
            } else {
                requestCameraPermission.launch(Manifest.permission.CAMERA)
            }
        }

        ensureCameraPermissionAndStart()
    }

    override fun onResume() {
        super.onResume()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            permissionPanel.visibility = View.GONE
            if (camera == null) {
                startCamera()
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        cameraExecutor.shutdownNow()
    }

    private fun ensureCameraPermissionAndStart() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            permissionPanel.visibility = View.GONE
            startCamera()
        } else {
            requestCameraPermission.launch(Manifest.permission.CAMERA)
        }
    }

    private fun showPermissionDeniedUi() {
        permissionPanel.visibility = View.VISIBLE
        torchBtn.visibility = View.GONE
        if (cameraPermissionDeniedPermanently) {
            permissionHintText.text =
                "相机权限已被拒绝。你可以点下方按钮去系统设置里打开「相机」权限，或直接从相册选二维码图片、粘贴连接链接。"
            permissionActionBtn.text = "去系统设置开启"
        } else {
            permissionHintText.text =
                "需要相机权限来扫描电脑屏幕上的 CCDesk 二维码。你也可以直接从相册选图或粘贴连接链接。"
            permissionActionBtn.text = "重新申请相机权限"
        }
    }

    private fun openAppSettings() {
        val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
            data = Uri.fromParts("package", packageName, null)
        }
        startActivity(intent)
    }

    private fun startCamera() {
        val providerFuture = ProcessCameraProvider.getInstance(this)
        providerFuture.addListener({
            val provider = try {
                providerFuture.get()
            } catch (_: Exception) {
                showBanner("相机启动失败，请重试或从相册选图")
                return@addListener
            }

            val preview = Preview.Builder().build().also {
                it.surfaceProvider = previewView.surfaceProvider
            }

            val analysis = ImageAnalysis.Builder()
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .build()
                .also {
                    it.setAnalyzer(cameraExecutor, QrFrameAnalyzer())
                }

            try {
                provider.unbindAll()
                val bound = provider.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
                camera = bound
                torchBtn.visibility = if (bound.cameraInfo.hasFlashUnit()) View.VISIBLE else View.GONE
            } catch (_: Exception) {
                showBanner("无法打开后置相机，你可以从相册选图或粘贴链接")
            }
        }, ContextCompat.getMainExecutor(this))
    }

    private inner class QrFrameAnalyzer : ImageAnalysis.Analyzer {
        private val reader = QRCodeReader()

        override fun analyze(image: ImageProxy) {
            if (handledResult.get()) {
                image.close()
                return
            }
            try {
                val plane = image.planes[0]
                val buffer = plane.buffer
                val data = ByteArray(buffer.remaining())
                buffer.get(data)

                val width = image.width
                val height = image.height
                val rowStride = plane.rowStride

                val yData = if (rowStride == width) {
                    data
                } else {
                    val packed = ByteArray(width * height)
                    for (row in 0 until height) {
                        System.arraycopy(data, row * rowStride, packed, row * width, width)
                    }
                    packed
                }

                val source = PlanarYUVLuminanceSource(yData, width, height, 0, 0, width, height, false)
                val decoded = tryDecode(reader, source)
                if (decoded != null) {
                    runOnUiThread { onQrTextDecoded(decoded) }
                }
            } catch (_: Exception) {
            } finally {
                image.close()
            }
        }
    }

    private fun decodeQrFromUri(uri: Uri) {
        cameraExecutor.execute {
            val bitmap = loadScaledBitmap(uri, 1600)
            if (bitmap == null) {
                runOnUiThread { showBanner("无法读取这张图片") }
                return@execute
            }
            try {
                val w = bitmap.width
                val h = bitmap.height
                val pixels = IntArray(w * h)
                bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
                val source = RGBLuminanceSource(w, h, pixels)
                val decoded = tryDecode(QRCodeReader(), source)
                runOnUiThread {
                    if (decoded != null) {
                        onQrTextDecoded(decoded)
                    } else {
                        showBanner("图片里没有识别到二维码")
                    }
                }
            } finally {
                bitmap.recycle()
            }
        }
    }

    private fun tryDecode(reader: QRCodeReader, source: com.google.zxing.LuminanceSource): String? {
        try {
            reader.reset()
            return reader.decode(BinaryBitmap(HybridBinarizer(source)), qrHints).text
        } catch (_: Exception) {
        }
        return try {
            reader.reset()
            reader.decode(BinaryBitmap(HybridBinarizer(source.invert())), qrHints).text
        } catch (_: Exception) {
            null
        }
    }

    private fun loadScaledBitmap(uri: Uri, maxDim: Int): Bitmap? {
        return try {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null

            var sample = 1
            while (bounds.outWidth / sample > maxDim || bounds.outHeight / sample > maxDim) {
                sample *= 2
            }
            val opts = BitmapFactory.Options().apply { inSampleSize = sample }
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, opts) }
        } catch (_: Exception) {
            null
        }
    }

    private fun onQrTextDecoded(rawText: String) {
        if (handledResult.get()) return
        when (val parsed = PairingLinkParser.parse(rawText)) {
            is PairingParseResult.Success -> {
                if (handledResult.compareAndSet(false, true)) {
                    val resultIntent = Intent().putExtra(EXTRA_RAW_LINK, rawText.trim())
                    setResult(RESULT_OK, resultIntent)
                    finish()
                }
            }
            is PairingParseResult.Failure -> {
                val now = System.currentTimeMillis()
                if (now - lastInvalidMsgAt > 1800L) {
                    lastInvalidMsgAt = now
                    showBanner(parsed.reason)
                }
            }
        }
    }

    private fun showBanner(message: String) {
        statusBanner.text = message
        statusBanner.visibility = View.VISIBLE
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()
}
