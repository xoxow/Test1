package io.github.xoxow.candlelab;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;

import androidx.webkit.WebViewAssetLoader;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.zip.GZIPInputStream;

/**
 * 화면은 APK 안의 app.html(Backtest Lab)이고, 데이터는 GitHub 릴리스 "lab-data"에서 받는다.
 *
 * 앱 코드가 바뀔 때만 APK를 다시 설치하고, 매일 바뀌는 데이터는 앱이 스스로 받는다.
 *  1. 저장된 데이터가 있으면 바로 화면을 연다.
 *  2. 뒤에서 lab-manifest.json을 받아 버전이 바뀌었으면 .js.gz 파일들을 받는다.
 *  3. 압축을 풀어 SHA-256을 확인한 뒤에만 교체한다(중간에 끊기거나 서버 파일이 바뀌는 중이면 버린다).
 *  4. 화면이 이미 열려 있으면 위쪽 막대로 "새 데이터 · 눌러서 새로고침"을 알린다.
 */
public class MainActivity extends Activity {
    static final String BASE = "https://github.com/xoxow/Test1/releases/download/lab-data/";
    static final String[] FILES = {"lab-data.js", "lab-pit.js", "lab-ev.js"};
    static final String HOST = "appassets.androidplatform.net";
    static final String PAGE = "https://" + HOST + "/assets/app.html";
    static final long RECHECK_MS = 3 * 3600 * 1000L;

    // 화면이 앱을 거쳐 받을 수 있는 주소. 웹 페이지는 Yahoo·네이버 응답을 직접 못 읽어서(CORS) 앱이 대신 받는다
    static final Set<String> BRIDGE_HOSTS = new HashSet<>(Arrays.asList("query1.finance.yahoo.com", "query2.finance.yahoo.com", "fchart.stock.naver.com"));

    final ExecutorService io = Executors.newSingleThreadExecutor();
    final ExecutorService net = Executors.newFixedThreadPool(2);
    final Handler ui = new Handler(Looper.getMainLooper());

    WebView web;
    TextView splash, bar;
    File dataDir;
    SharedPreferences sp;
    boolean pageLoaded, checking;
    long lastCheck;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        dataDir = new File(getFilesDir(), "data");
        dataDir.mkdirs();
        sp = getSharedPreferences("lab", MODE_PRIVATE);
        int bg = getColor(R.color.page_bg), ink = getColor(R.color.ink);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(bg);
        // targetSdk 35부터 화면이 상태 표시줄 아래까지 그려지므로 시스템 막대만큼 안쪽으로 민다
        root.setOnApplyWindowInsetsListener((v, ins) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets i = ins.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                v.setPadding(i.left, i.top, i.right, i.bottom);
            }
            return ins;
        });

        web = new WebView(this);
        web.setBackgroundColor(bg);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);   // 화면 설정(종목, 표시 방식)을 localStorage에 저장한다
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);

        WebViewAssetLoader loader = new WebViewAssetLoader.Builder()
                .setDomain(HOST)
                .addPathHandler("/assets/", new WebViewAssetLoader.AssetsPathHandler(this))
                .addPathHandler("/data/", new WebViewAssetLoader.InternalStoragePathHandler(this, dataDir))
                .build();
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                return loader.shouldInterceptRequest(req.getUrl());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (HOST.equals(u.getHost())) return false;
                try {   // 뉴스 기사 같은 바깥 링크는 브라우저로 연다
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (ActivityNotFoundException ignored) {
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                pageLoaded = true;
            }
        });
        // 이 WebView에는 앱 안의 페이지만 열린다(바깥 링크는 브라우저로 보냄). 그래서 다리를 열어도 남의 페이지가 쓰지 못한다
        web.addJavascriptInterface(new Bridge(), "CandleNative");
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));

        splash = new TextView(this);
        splash.setBackgroundColor(bg);
        splash.setTextColor(ink);
        splash.setTextSize(16);
        splash.setGravity(Gravity.CENTER);
        splash.setPadding(48, 48, 48, 48);
        root.addView(splash, new FrameLayout.LayoutParams(-1, -1));

        bar = new TextView(this);
        bar.setBackgroundColor(0xFF2457FF);
        bar.setTextColor(0xFFFFFFFF);
        bar.setTextSize(14);
        bar.setGravity(Gravity.CENTER);
        bar.setPadding(24, 28, 24, 28);
        bar.setVisibility(View.GONE);
        bar.setOnClickListener(v -> {
            bar.setVisibility(View.GONE);
            web.reload();
        });
        root.addView(bar, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP));
        setContentView(root);

        if (haveData()) {
            showPage();
        } else {
            showSplash("데이터 받는 중…\n(처음 한 번, 약 3MB)", false);
        }
        check();
    }

    @Override
    protected void onPause() {
        // 화면이 가려지면 페이지에 알려 실시간 연결(바이낸스)을 끊게 한다
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        // 앱을 며칠씩 켜 둔 채로 써도 데이터가 갱신되도록 돌아올 때마다 확인한다
        if (lastCheck > 0 && System.currentTimeMillis() - lastCheck > RECHECK_MS) check();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        io.shutdownNow();
        net.shutdownNow();
        web.destroy();
        super.onDestroy();
    }

    /** 페이지가 CandleNative.get(id, url)로 부르면 받아서 window.__nativeDone(id, ok, text)로 돌려준다. */
    class Bridge {
        // 차트 전체화면: 상태 표시줄·내비게이션 바를 숨긴다(가장자리에서 밀면 잠깐 나타남)
        @JavascriptInterface
        public void immersive(boolean on) {
            runOnUiThread(() -> {
                if (Build.VERSION.SDK_INT >= 30) {
                    WindowInsetsController c = getWindow().getInsetsController();
                    if (c == null) return;
                    if (on) { c.hide(WindowInsets.Type.systemBars()); c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE); }
                    else c.show(WindowInsets.Type.systemBars());
                } else {
                    getWindow().getDecorView().setSystemUiVisibility(on ? (View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE) : 0);
                }
            });
        }

        @JavascriptInterface
        public void get(String id, String url) {
            net.execute(() -> {
                String js;
                try {
                    Uri u = Uri.parse(url);
                    if (!"https".equals(u.getScheme()) || !BRIDGE_HOSTS.contains(u.getHost())) throw new IOException("허용되지 않은 주소");
                    String body = new String(MainActivity.get(url, "Mozilla/5.0"), StandardCharsets.UTF_8);
                    js = "window.__nativeDone(" + JSONObject.quote(id) + ",true," + JSONObject.quote(body) + ")";
                } catch (Exception e) {
                    js = "window.__nativeDone(" + JSONObject.quote(id) + ",false," + JSONObject.quote(String.valueOf(e.getMessage())) + ")";
                }
                final String fJs = js;
                ui.post(() -> {
                    if (!isDestroyed()) web.evaluateJavascript(fJs, null);
                });
            });
        }
    }

    boolean haveData() {
        for (String f : FILES) if (!new File(dataDir, f).isFile()) return false;
        return true;
    }

    void showPage() {
        splash.setVisibility(View.GONE);
        web.loadUrl(PAGE);
    }

    void showSplash(String msg, boolean retry) {
        splash.setText(msg);
        splash.setVisibility(View.VISIBLE);
        splash.setOnClickListener(retry ? v -> {
            showSplash("데이터 받는 중…", false);
            check();
        } : null);
    }

    void check() {
        if (checking) return;
        checking = true;
        lastCheck = System.currentTimeMillis();
        io.execute(() -> {
            String err = null, built = null;
            boolean changed = false;
            try {
                JSONObject m = new JSONObject(new String(get(BASE + "lab-manifest.json"), StandardCharsets.UTF_8));
                String version = m.getString("version");
                built = m.optString("built", version);
                if (!version.equals(sp.getString("version", "")) || !haveData()) {
                    JSONObject files = m.getJSONObject("files");
                    File[] tmp = new File[FILES.length];
                    for (int i = 0; i < FILES.length; i++) {
                        tmp[i] = download(FILES[i], files.getJSONObject(FILES[i]).getString("sha256"));
                    }
                    for (int i = 0; i < FILES.length; i++) {
                        if (!tmp[i].renameTo(new File(dataDir, FILES[i]))) throw new IOException("파일 교체 실패");
                    }
                    sp.edit().putString("version", version).putString("built", built).apply();
                    changed = true;
                }
            } catch (Exception e) {
                err = e.getClass().getSimpleName() + ": " + e.getMessage();
            }
            final String fErr = err, fBuilt = built;
            final boolean fChanged = changed;
            ui.post(() -> {
                checking = false;
                if (isFinishing() || isDestroyed()) return;
                if (fErr != null) {
                    if (!haveData()) showSplash("데이터를 받지 못했습니다.\n인터넷 연결을 확인하고 화면을 누르면 다시 시도합니다.\n\n" + fErr, true);
                    return;   // 저장된 데이터가 있으면 조용히 그것을 계속 쓴다
                }
                if (!pageLoaded && splash.getVisibility() == View.VISIBLE) {
                    showPage();
                } else if (fChanged) {
                    bar.setText("새 데이터 (" + fBuilt + ") · 눌러서 새로고침");
                    bar.setVisibility(View.VISIBLE);
                }
            });
        });
    }

    /** name.gz를 받아 풀고 SHA-256이 맞으면 임시 파일을 돌려준다. */
    File download(String name, String sha) throws Exception {
        File gz = new File(getCacheDir(), name + ".gz");
        File out = new File(dataDir, name + ".tmp");
        try (OutputStream o = new FileOutputStream(gz)) {
            o.write(get(BASE + name + ".gz"));
        }
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new GZIPInputStream(new FileInputStream(gz)); OutputStream o = new FileOutputStream(out)) {
            byte[] buf = new byte[1 << 16];
            for (int n; (n = in.read(buf)) > 0; ) {
                md.update(buf, 0, n);
                o.write(buf, 0, n);
            }
        }
        gz.delete();
        StringBuilder hex = new StringBuilder();
        for (byte b : md.digest()) hex.append(String.format("%02x", b));
        if (!hex.toString().equals(sha)) {
            out.delete();
            throw new IOException(name + " 확인값 불일치(서버 갱신 중일 수 있음)");
        }
        return out;
    }

    static byte[] get(String url) throws IOException {
        return get(url, "CandleLab-Android");
    }

    static byte[] get(String url, String ua) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(15000);
        c.setReadTimeout(60000);
        c.setInstanceFollowRedirects(true);   // github.com → 릴리스 파일 저장소로 넘겨준다
        c.setUseCaches(false);
        c.setRequestProperty("User-Agent", ua);
        try {
            int code = c.getResponseCode();
            if (code != 200) throw new IOException("HTTP " + code + " " + url.substring(url.lastIndexOf('/') + 1));
            try (InputStream in = c.getInputStream()) {
                java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[1 << 16];
                for (int n; (n = in.read(buf)) > 0; ) b.write(buf, 0, n);
                return b.toByteArray();
            }
        } finally {
            c.disconnect();
        }
    }
}
