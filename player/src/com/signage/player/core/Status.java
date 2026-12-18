package com.signage.player.core;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

/**
 * What the player is doing, written to {@code status.json} so the PC app can
 * confirm exactly which file is on screen.
 */
public final class Status {
    public String appVersion = "";
    public String state = "starting";   // starting | playing | idle | error
    public MediaItem current;
    public long currentStartedAt;
    public List<MediaItem> playlist = new ArrayList<>();
    public String contentDir = "";
    public int rotation;
    public long heartbeat;
    public long startedAt;
    public final List<String> errors = new ArrayList<>();   // newest last, capped

    private static final int MAX_ERRORS = 20;

    public void addError(long when, String message) {
        errors.add(iso(when) + " " + message);
        while (errors.size() > MAX_ERRORS) errors.remove(0);
    }

    public String toJson() {
        StringBuilder sb = new StringBuilder(512);
        sb.append("{\n");
        field(sb, "app_version", appVersion).append(",\n");
        field(sb, "state", state).append(",\n");
        sb.append("  \"current\": ");
        if (current == null) {
            sb.append("null");
        } else {
            sb.append("{");
            sb.append("\"name\": ").append(quote(current.name)).append(", ");
            sb.append("\"path\": ").append(quote(current.path)).append(", ");
            sb.append("\"type\": ").append(quote(current.type.name().toLowerCase(Locale.ROOT))).append(", ");
            sb.append("\"size\": ").append(current.size).append(", ");
            sb.append("\"started_at\": ").append(quote(iso(currentStartedAt)));
            sb.append("}");
        }
        sb.append(",\n  \"playlist\": [");
        for (int i = 0; i < playlist.size(); i++) {
            if (i > 0) sb.append(", ");
            sb.append(quote(playlist.get(i).name));
        }
        sb.append("],\n");
        field(sb, "content_dir", contentDir).append(",\n");
        sb.append("  \"rotation\": ").append(rotation).append(",\n");
        sb.append("  \"heartbeat_ms\": ").append(heartbeat).append(",\n");
        field(sb, "heartbeat", iso(heartbeat)).append(",\n");
        field(sb, "started_at", iso(startedAt)).append(",\n");
        sb.append("  \"errors\": [");
        for (int i = 0; i < errors.size(); i++) {
            if (i > 0) sb.append(", ");
            sb.append(quote(errors.get(i)));
        }
        sb.append("]\n}\n");
        return sb.toString();
    }

    private static StringBuilder field(StringBuilder sb, String key, String value) {
        return sb.append("  ").append(quote(key)).append(": ").append(quote(value));
    }

    public static String iso(long millis) {
        if (millis <= 0) return "";
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssZ", Locale.US);
        f.setTimeZone(TimeZone.getDefault());
        return f.format(new Date(millis));
    }

    public static String quote(String s) {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder(s.length() + 2);
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) sb.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
                    else sb.append(c);
            }
        }
        return sb.append('"').toString();
    }
}
