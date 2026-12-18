package com.signage.player;

import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Matrix;
import android.graphics.SurfaceTexture;
import android.media.MediaPlayer;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.FileObserver;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

import com.signage.player.core.MediaItem;
import com.signage.player.core.MediaType;
import com.signage.player.core.PlayerConfig;
import com.signage.player.core.Playlist;
import com.signage.player.core.Status;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Full-screen player. Loops every playable file in the content folder (or shows an
 * image slideshow), and reloads by itself when the folder or config changes.
 *
 * Content folder: /sdcard/Android/data/com.signage.player/files/content/
 * Config:         /sdcard/Android/data/com.signage.player/files/config.properties
 * Status:         /sdcard/Android/data/com.signage.player/files/status.json
 */
public class MainActivity extends Activity implements TextureView.SurfaceTextureListener {
    private static final String TAG = "SignagePlayer";
    public static final String ACTION_RELOAD = "com.signage.player.RELOAD";

    private static final long RESCAN_MS = 5_000;
    private static final long HEARTBEAT_MS = 30_000;
    private static final long DEBOUNCE_MS = 1_500;
    private static final long STALL_MS = 20_000;
    private static final long ERROR_SKIP_MS = 1_000;

    private final Handler handler = new Handler(Looper.getMainLooper());

    private File filesDir;
    private File contentDir;
    private File configFile;
    private File statusFile;

    private FrameLayout root;
    private FrameLayout stage;
    private TextureView videoView;
    private ImageView imageView;
    private TextView infoView;

    private MediaPlayer player;
    private Surface surface;
    private Bitmap currentBitmap;
    private int videoWidth;
    private int videoHeight;

    private PlayerConfig config = PlayerConfig.defaults();
    private long configStamp = -1;
    private List<MediaItem> playlist = new ArrayList<>();
    private String signature = "";
    private int index = -1;
    private MediaItem current;
    private int consecutiveFailures;
    private boolean started;
    private boolean waitingForSurface;

    private long lastVideoPos = -1;
    private long lastVideoPosAt;

    private final Status status = new Status();
    private FileObserver contentObserver;
    private FileObserver filesObserver;
    private long lastBackPress;
    private int backPresses;

    // ------------------------------------------------------------------ lifecycle

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window w = getWindow();
        w.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
            | WindowManager.LayoutParams.FLAG_FULLSCREEN
            | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
            | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
            | WindowManager.LayoutParams.FLAG_DISMISS_KEYGUARD);

        File ext = getExternalFilesDir(null);
        filesDir = ext != null ? ext : getFilesDir();
        contentDir = new File(filesDir, "content");
        //noinspection ResultOfMethodCallIgnored
        contentDir.mkdirs();
        configFile = new File(filesDir, "config.properties");
        statusFile = new File(filesDir, "status.json");

        status.appVersion = BuildInfo.VERSION_NAME;
        status.startedAt = System.currentTimeMillis();
        status.contentDir = contentDir.getAbsolutePath();

        buildViews();
        hideSystemUi();
    }

    @Override
    protected void onStart() {
        super.onStart();
        started = true;
        Watchdog.playerVisible = true;
        registerReceiver(reloadReceiver, new IntentFilter(ACTION_RELOAD));
        startWatching();
        handler.post(rescanTask);
        handler.postDelayed(heartbeatTask, HEARTBEAT_MS);
        reload("start");
    }

    @Override
    protected void onStop() {
        started = false;
        Watchdog.playerVisible = false;
        Watchdog.playerLeftAt = Math.max(1, SystemClock.uptimeMillis());
        handler.removeCallbacksAndMessages(null);
        stopWatching();
        try {
            unregisterReceiver(reloadReceiver);
        } catch (IllegalArgumentException ignored) {
        }
        releasePlayer();
        status.state = "stopped";
        writeStatus();
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        releasePlayer();
        if (surface != null) surface.release();
        recycleBitmap();
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) hideSystemUi();
    }

    /** Back does nothing, so nobody closes the player by accident. Pressing it 5 times in 3 s opens Settings. */
    @Override
    public void onBackPressed() {
        long now = SystemClock.uptimeMillis();
        backPresses = (now - lastBackPress < 3_000) ? backPresses + 1 : 1;
        lastBackPress = now;
        if (backPresses >= 5) {
            backPresses = 0;
            try {
                startActivity(new Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } catch (Exception e) {
                Log.w(TAG, "Could not open settings", e);
            }
        }
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            onBackPressed();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    // ------------------------------------------------------------------ views

    private void buildViews() {
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        stage = new FrameLayout(this);
        stage.setBackgroundColor(Color.BLACK);

        videoView = new TextureView(this);
        videoView.setSurfaceTextureListener(this);
        imageView = new ImageView(this);
        imageView.setBackgroundColor(Color.BLACK);
        imageView.setVisibility(View.GONE);
        infoView = new TextView(this);
        infoView.setTextColor(0xFF9E9E9E);
        infoView.setTextSize(18);
        infoView.setGravity(Gravity.CENTER);
        infoView.setVisibility(View.GONE);

        FrameLayout.LayoutParams match = new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        stage.addView(videoView, new FrameLayout.LayoutParams(match));
        stage.addView(imageView, new FrameLayout.LayoutParams(match));
        stage.addView(infoView, new FrameLayout.LayoutParams(match));
        root.addView(stage, new FrameLayout.LayoutParams(match));
        root.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if (r - l != or - ol || b - t != ob - ot) handler.post(this::applyRotation);
        });
        setContentView(root);
    }

    @SuppressWarnings("deprecation")
    private void hideSystemUi() {
        getWindow().getDecorView().setSystemUiVisibility(
            View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
    }

    /** Rotate the whole stage for screens mounted in portrait (or upside down). */
    private void applyRotation() {
        int w = root.getWidth();
        int h = root.getHeight();
        if (w == 0 || h == 0) return;
        int rot = config.rotation;
        boolean sideways = rot == 90 || rot == 270;
        int sw = sideways ? h : w;
        int sh = sideways ? w : h;
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) stage.getLayoutParams();
        if (lp.width != sw || lp.height != sh) {
            lp.width = sw;
            lp.height = sh;
            stage.setLayoutParams(lp);
        }
        stage.setPivotX(sw / 2f);
        stage.setPivotY(sh / 2f);
        stage.setTranslationX((w - sw) / 2f);
        stage.setTranslationY((h - sh) / 2f);
        stage.setRotation(rot);
        handler.post(this::applyVideoTransform);
    }

    private int stageWidth() {
        return stage.getLayoutParams().width > 0 ? stage.getLayoutParams().width : stage.getWidth();
    }

    private int stageHeight() {
        return stage.getLayoutParams().height > 0 ? stage.getLayoutParams().height : stage.getHeight();
    }

    /** Fit / fill / stretch the video inside the stage. */
    private void applyVideoTransform() {
        int vw = stageWidth();
        int vh = stageHeight();
        if (vw <= 0 || vh <= 0 || videoWidth <= 0 || videoHeight <= 0) return;
        Matrix m = new Matrix();
        if (!"stretch".equals(config.scale)) {
            float sx = (float) vw / videoWidth;
            float sy = (float) vh / videoHeight;
            float s = "fill".equals(config.scale) ? Math.max(sx, sy) : Math.min(sx, sy);
            m.setScale(videoWidth * s / vw, videoHeight * s / vh, vw / 2f, vh / 2f);
        }
        videoView.setTransform(m);
        videoView.invalidate();
    }

    // ------------------------------------------------------------------ content

    private void loadConfig() {
        long stamp = configFile.exists() ? configFile.lastModified() ^ configFile.length() : 0;
        if (stamp == configStamp) return;
        configStamp = stamp;
        PlayerConfig c = PlayerConfig.defaults();
        if (configFile.exists()) {
            try (InputStream in = new FileInputStream(configFile)) {
                c = PlayerConfig.load(in);
            } catch (Exception e) {
                status.addError(System.currentTimeMillis(), "config.properties unreadable: " + e.getMessage());
            }
        }
        config = c;
        status.rotation = c.rotation;
        imageView.setScaleType("fill".equals(c.scale) ? ImageView.ScaleType.CENTER_CROP
            : "stretch".equals(c.scale) ? ImageView.ScaleType.FIT_XY : ImageView.ScaleType.FIT_CENTER);
        applyRotation();
    }

    private List<MediaItem> scan() {
        File[] files = contentDir.listFiles();
        List<MediaItem.FileInfo> infos = new ArrayList<>();
        if (files != null) {
            for (File f : files) {
                infos.add(new MediaItem.FileInfo(f.getName(), f.getAbsolutePath(), f.length(), f.lastModified(), f.isFile()));
            }
        }
        return Playlist.build(infos, config);
    }

    /** Rebuild the playlist and start from the first item. */
    private void reload(String why) {
        if (!started) return;
        Log.i(TAG, "reload: " + why);
        handler.removeCallbacks(advanceTask);
        handler.removeCallbacks(debouncedCheck);
        String oldConfig = config.signature();
        loadConfig();
        playlist = scan();
        signature = Playlist.signature(playlist) + "#" + config.signature();
        status.playlist = playlist;
        consecutiveFailures = 0;
        index = -1;
        if (!oldConfig.equals(config.signature())) applyRotation();
        if (playlist.isEmpty()) {
            showIdle(null);
        } else {
            next();
        }
    }

    /** Reload only if the folder or the config really changed. */
    private void checkForChanges() {
        if (!started) return;
        long before = configStamp;
        loadConfig();
        List<MediaItem> now = scan();
        String sig = Playlist.signature(now) + "#" + config.signature();
        if (!sig.equals(signature) || before != configStamp) {
            reload("content changed");
        }
    }

    private void next() {
        handler.removeCallbacks(advanceTask);
        if (playlist.isEmpty()) {
            showIdle(null);
            return;
        }
        if (consecutiveFailures >= playlist.size()) {
            showIdle("None of the files could be played. Waiting for new content.");
            return;
        }
        index = (index + 1) % playlist.size();
        play(playlist.get(index));
    }

    private void play(MediaItem item) {
        current = item;
        infoView.setVisibility(View.GONE);
        if (item.type == MediaType.VIDEO) {
            playVideo(item);
        } else {
            playImage(item);
        }
    }

    private void markStarted(MediaItem item) {
        consecutiveFailures = 0;
        status.state = "playing";
        status.current = item;
        status.currentStartedAt = System.currentTimeMillis();
        writeStatus();
    }

    private void fail(MediaItem item, String why) {
        Log.w(TAG, "cannot play " + item.name + ": " + why);
        status.addError(System.currentTimeMillis(), item.name + ": " + why);
        consecutiveFailures++;
        releasePlayer();
        writeStatus();
        handler.postDelayed(this::next, ERROR_SKIP_MS);
    }

    // ------------------------------------------------------------------ video

    private void playVideo(final MediaItem item) {
        handler.removeCallbacks(advanceTask);
        recycleBitmapLater();
        imageView.setVisibility(View.GONE);
        videoView.setVisibility(View.VISIBLE);
        if (surface == null) {
            waitingForSurface = true;
            return;
        }
        waitingForSurface = false;
        releasePlayer();
        final MediaPlayer mp = new MediaPlayer();
        player = mp;
        try {
            mp.setDataSource(item.path);
            mp.setSurface(surface);
            mp.setLooping(playlist.size() == 1);   // a single video loops without a gap
            float vol = config.volume / 100f;
            mp.setVolume(vol, vol);
            mp.setOnVideoSizeChangedListener((p, w, h) -> {
                videoWidth = w;
                videoHeight = h;
                applyVideoTransform();
            });
            mp.setOnPreparedListener(p -> {
                if (p != player) return;
                videoWidth = p.getVideoWidth();
                videoHeight = p.getVideoHeight();
                applyVideoTransform();
                p.start();
                lastVideoPos = -1;
                lastVideoPosAt = SystemClock.uptimeMillis();
                markStarted(item);
            });
            mp.setOnCompletionListener(p -> {
                if (p == player && !p.isLooping()) next();
            });
            mp.setOnErrorListener((p, what, extra) -> {
                if (p == player) fail(item, "media error " + what + "/" + extra);
                return true;
            });
            mp.prepareAsync();
        } catch (Exception e) {
            fail(item, e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private void releasePlayer() {
        MediaPlayer mp = player;
        player = null;
        if (mp != null) {
            try {
                mp.reset();
            } catch (Exception ignored) {
            }
            mp.release();
        }
    }

    @Override
    public void onSurfaceTextureAvailable(SurfaceTexture st, int width, int height) {
        surface = new Surface(st);
        if (waitingForSurface && current != null && current.type == MediaType.VIDEO) {
            playVideo(current);
        }
    }

    @Override
    public void onSurfaceTextureSizeChanged(SurfaceTexture st, int width, int height) {
        applyVideoTransform();
    }

    @Override
    public boolean onSurfaceTextureDestroyed(SurfaceTexture st) {
        releasePlayer();
        if (surface != null) surface.release();
        surface = null;
        waitingForSurface = current != null && current.type == MediaType.VIDEO;
        return true;
    }

    @Override
    public void onSurfaceTextureUpdated(SurfaceTexture st) {
    }

    // ------------------------------------------------------------------ images

    private void playImage(MediaItem item) {
        releasePlayer();
        Bitmap bmp = decode(item.path, Math.max(stageWidth(), 640), Math.max(stageHeight(), 360));
        if (bmp == null) {
            fail(item, "image could not be decoded");
            return;
        }
        Bitmap old = currentBitmap;
        currentBitmap = bmp;
        imageView.setImageBitmap(bmp);
        imageView.setVisibility(View.VISIBLE);
        videoView.setVisibility(View.INVISIBLE);   // keep its surface alive for the next video
        if (old != null && old != bmp) old.recycle();
        markStarted(item);
        if (playlist.size() > 1) handler.postDelayed(advanceTask, config.imageSeconds * 1000L);
    }

    private static Bitmap decode(String path, int maxW, int maxH) {
        try {
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(path, o);
            if (o.outWidth <= 0 || o.outHeight <= 0) return null;
            int sample = 1;
            while (o.outWidth / (sample * 2) >= maxW && o.outHeight / (sample * 2) >= maxH) sample *= 2;
            BitmapFactory.Options d = new BitmapFactory.Options();
            d.inSampleSize = sample;
            return BitmapFactory.decodeFile(path, d);
        } catch (OutOfMemoryError e) {
            return null;
        }
    }

    private void recycleBitmapLater() {
        final Bitmap old = currentBitmap;
        currentBitmap = null;
        if (old != null) {
            handler.postDelayed(() -> {
                if (imageView.getVisibility() != View.VISIBLE) imageView.setImageDrawable(null);
                old.recycle();
            }, 500);
        }
    }

    private void recycleBitmap() {
        imageView.setImageDrawable(null);
        if (currentBitmap != null) currentBitmap.recycle();
        currentBitmap = null;
    }

    // ------------------------------------------------------------------ idle

    private void showIdle(String problem) {
        releasePlayer();
        handler.removeCallbacks(advanceTask);
        recycleBitmap();
        imageView.setVisibility(View.GONE);
        current = null;
        status.current = null;
        status.state = problem == null ? "idle" : "error";
        if (config.showIdleInfo || problem != null) {
            StringBuilder sb = new StringBuilder();
            sb.append(problem != null ? problem : "No content yet").append("\n\n");
            sb.append(Build.MODEL).append("  ·  ").append(ipAddress()).append("\n");
            sb.append("Signage Player ").append(BuildInfo.VERSION_NAME);
            infoView.setText(sb.toString());
            infoView.setVisibility(View.VISIBLE);
        } else {
            infoView.setVisibility(View.GONE);
        }
        writeStatus();
    }

    private String ipAddress() {
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InetAddress a : Collections.list(ni.getInetAddresses())) {
                    if (a instanceof Inet4Address && !a.isLoopbackAddress()) return a.getHostAddress();
                }
            }
        } catch (Exception ignored) {
        }
        return "no network";
    }

    // ------------------------------------------------------------------ status

    private void writeStatus() {
        status.heartbeat = System.currentTimeMillis();
        File tmp = new File(filesDir, "status.json.tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) {
            out.write(status.toJson().getBytes("UTF-8"));
            out.getFD().sync();
        } catch (Exception e) {
            Log.w(TAG, "status write failed", e);
            return;
        }
        if (!tmp.renameTo(statusFile)) {
            //noinspection ResultOfMethodCallIgnored
            statusFile.delete();
            //noinspection ResultOfMethodCallIgnored
            tmp.renameTo(statusFile);
        }
    }

    // ------------------------------------------------------------------ watching

    private void startWatching() {
        int mask = FileObserver.CLOSE_WRITE | FileObserver.MOVED_TO | FileObserver.MOVED_FROM
            | FileObserver.DELETE | FileObserver.CREATE;
        contentObserver = new FileObserver(contentDir.getAbsolutePath(), mask) {
            @Override public void onEvent(int event, String path) {
                scheduleCheck();
            }
        };
        filesObserver = new FileObserver(filesDir.getAbsolutePath(), mask) {
            @Override public void onEvent(int event, String path) {
                if ("config.properties".equals(path)) scheduleCheck();
            }
        };
        contentObserver.startWatching();
        filesObserver.startWatching();
    }

    private void stopWatching() {
        if (contentObserver != null) contentObserver.stopWatching();
        if (filesObserver != null) filesObserver.stopWatching();
        contentObserver = null;
        filesObserver = null;
    }

    private void scheduleCheck() {
        handler.removeCallbacks(debouncedCheck);
        handler.postDelayed(debouncedCheck, DEBOUNCE_MS);
    }

    private final Runnable debouncedCheck = this::checkForChanges;

    private final Runnable advanceTask = this::next;

    /** Folder events can be missed on shared storage, so also look every few seconds. */
    private final Runnable rescanTask = new Runnable() {
        @Override public void run() {
            if (!started) return;
            if (!contentDir.isDirectory()) {
                //noinspection ResultOfMethodCallIgnored
                contentDir.mkdirs();
            }
            checkForChanges();
            handler.postDelayed(this, RESCAN_MS);
        }
    };

    /** Writes status regularly and restarts a video that has frozen. */
    private final Runnable heartbeatTask = new Runnable() {
        @Override public void run() {
            if (!started) return;
            MediaPlayer mp = player;
            if (mp != null && current != null && current.type == MediaType.VIDEO) {
                try {
                    long pos = mp.getCurrentPosition();
                    long now = SystemClock.uptimeMillis();
                    if (pos != lastVideoPos) {
                        lastVideoPos = pos;
                        lastVideoPosAt = now;
                    } else if (now - lastVideoPosAt > STALL_MS) {
                        status.addError(System.currentTimeMillis(), current.name + ": playback stalled, restarting");
                        lastVideoPosAt = now;
                        playVideo(current);
                    }
                } catch (IllegalStateException ignored) {
                }
            }
            writeStatus();
            handler.postDelayed(this, HEARTBEAT_MS);
        }
    };

    private final BroadcastReceiver reloadReceiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            configStamp = -1;
            reload("reload broadcast");
        }
    };
}
