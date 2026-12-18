package com.signage.player.core;

import java.util.Locale;

/** What kind of media a file is, judged by its extension. */
public enum MediaType {
    VIDEO, IMAGE;

    private static final String[] VIDEO_EXT = {
        "mp4", "m4v", "mkv", "mov", "avi", "ts", "webm", "3gp", "mpg", "mpeg", "wmv", "flv"
    };
    private static final String[] IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "bmp", "gif"};

    /** The type for a file name, or null if it is not something we play. */
    public static MediaType forName(String name) {
        int dot = name.lastIndexOf('.');
        if (dot < 0 || dot == name.length() - 1) return null;
        String ext = name.substring(dot + 1).toLowerCase(Locale.ROOT);
        for (String e : VIDEO_EXT) if (e.equals(ext)) return VIDEO;
        for (String e : IMAGE_EXT) if (e.equals(ext)) return IMAGE;
        return null;
    }
}
