package com.signage.player.core;

import java.io.IOException;
import java.io.InputStream;
import java.util.Locale;
import java.util.Properties;

/**
 * Settings read from {@code config.properties} next to the content folder.
 * Every value is optional; anything missing or invalid falls back to the default.
 *
 * <pre>
 * rotation=0            # 0, 90, 180 or 270 (clockwise), for screens mounted in portrait
 * image_seconds=10      # how long each image shows in a slideshow
 * order=name            # name | newest | oldest
 * play=all              # all (loop every file) | latest (only the newest file)
 * scale=fit             # fit (letterbox) | fill (crop) | stretch
 * volume=100            # 0-100
 * show_idle_info=true   # when there is no content, show a small help text
 * </pre>
 */
public final class PlayerConfig {
    public int rotation = 0;
    public int imageSeconds = 10;
    public String order = "name";
    public String play = "all";
    public String scale = "fit";
    public int volume = 100;
    public boolean showIdleInfo = true;

    public static PlayerConfig defaults() {
        return new PlayerConfig();
    }

    public static PlayerConfig load(InputStream in) throws IOException {
        Properties p = new Properties();
        p.load(in);
        return from(p);
    }

    public static PlayerConfig from(Properties p) {
        PlayerConfig c = new PlayerConfig();
        int rot = intValue(p, "rotation", 0, 0, 359);
        c.rotation = (rot == 90 || rot == 180 || rot == 270) ? rot : 0;
        c.imageSeconds = intValue(p, "image_seconds", 10, 1, 86400);
        c.order = choice(p, "order", "name", "name", "newest", "oldest");
        c.play = choice(p, "play", "all", "all", "latest");
        c.scale = choice(p, "scale", "fit", "fit", "fill", "stretch");
        c.volume = intValue(p, "volume", 100, 0, 100);
        String idle = p.getProperty("show_idle_info", "true").trim().toLowerCase(Locale.ROOT);
        c.showIdleInfo = !(idle.equals("false") || idle.equals("0") || idle.equals("no"));
        return c;
    }

    private static int intValue(Properties p, String key, int def, int min, int max) {
        String v = p.getProperty(key);
        if (v == null) return def;
        try {
            int n = Integer.parseInt(v.trim());
            return (n < min || n > max) ? def : n;
        } catch (NumberFormatException e) {
            return def;
        }
    }

    private static String choice(Properties p, String key, String def, String... allowed) {
        String v = p.getProperty(key);
        if (v == null) return def;
        v = v.trim().toLowerCase(Locale.ROOT);
        for (String a : allowed) if (a.equals(v)) return a;
        return def;
    }

    /** Identity of the settings, to tell whether they changed. */
    public String signature() {
        return rotation + "|" + imageSeconds + "|" + order + "|" + play + "|" + scale + "|" + volume + "|" + showIdleInfo;
    }
}
