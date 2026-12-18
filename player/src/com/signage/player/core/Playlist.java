package com.signage.player.core;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

/** Builds the play order from a directory listing. Pure Java so it can be tested off-device. */
public final class Playlist {
    private Playlist() {}

    /** True for files the pusher is still writing or that are hidden. */
    public static boolean isIgnored(String name) {
        String n = name.toLowerCase(Locale.ROOT);
        return n.startsWith(".") || n.endsWith(".tmp") || n.endsWith(".part") || n.endsWith(".partial")
            || n.endsWith(".crdownload");
    }

    public static List<MediaItem> build(List<MediaItem.FileInfo> files, PlayerConfig cfg) {
        List<MediaItem> items = new ArrayList<>();
        if (files == null) return items;
        for (MediaItem.FileInfo f : files) {
            if (!f.isFile || f.size <= 0 || isIgnored(f.name)) continue;
            MediaType t = MediaType.forName(f.name);
            if (t == null) continue;
            items.add(new MediaItem(f.name, f.path, t, f.size, f.lastModified));
        }
        Comparator<MediaItem> byName = new Comparator<MediaItem>() {
            @Override public int compare(MediaItem a, MediaItem b) {
                int c = a.name.compareToIgnoreCase(b.name);
                return c != 0 ? c : a.name.compareTo(b.name);
            }
        };
        Comparator<MediaItem> newest = new Comparator<MediaItem>() {
            @Override public int compare(MediaItem a, MediaItem b) {
                int c = Long.compare(b.lastModified, a.lastModified);
                return c != 0 ? c : byName.compare(a, b);
            }
        };
        if ("newest".equals(cfg.order)) {
            Collections.sort(items, newest);
        } else if ("oldest".equals(cfg.order)) {
            Collections.sort(items, new Comparator<MediaItem>() {
                @Override public int compare(MediaItem a, MediaItem b) {
                    int c = Long.compare(a.lastModified, b.lastModified);
                    return c != 0 ? c : byName.compare(a, b);
                }
            });
        } else {
            Collections.sort(items, byName);
        }
        if ("latest".equals(cfg.play) && items.size() > 1) {
            List<MediaItem> copy = new ArrayList<>(items);
            Collections.sort(copy, newest);
            items = new ArrayList<>();
            items.add(copy.get(0));
        }
        return items;
    }

    /** Identity of a playlist: changes whenever a file is added, removed or replaced. */
    public static String signature(List<MediaItem> items) {
        StringBuilder sb = new StringBuilder();
        for (MediaItem i : items) {
            sb.append(i.name).append('|').append(i.size).append('|').append(i.lastModified).append('\n');
        }
        return sb.toString();
    }
}
