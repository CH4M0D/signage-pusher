package com.signage.player.core;

import java.io.ByteArrayInputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Plain-Java tests for the player's logic. Run by build.py on the PC; no Android needed. */
public final class CoreTests {
    private static int passed;
    private static final List<String> failures = new ArrayList<>();

    public static void main(String[] args) throws Exception {
        for (Method m : CoreTests.class.getDeclaredMethods()) {
            if (!m.getName().startsWith("test")) continue;
            try {
                m.invoke(null);
                passed++;
            } catch (java.lang.reflect.InvocationTargetException e) {
                failures.add(m.getName() + ": " + e.getCause());
            }
        }
        for (String f : failures) System.out.println("FAIL " + f);
        System.out.println(passed + " passed, " + failures.size() + " failed");
        if (!failures.isEmpty()) System.exit(1);
    }

    private static void check(boolean cond, String msg) {
        if (!cond) throw new AssertionError(msg);
    }

    private static void eq(Object expected, Object actual) {
        if (expected == null ? actual != null : !expected.equals(actual)) {
            throw new AssertionError("expected <" + expected + "> but was <" + actual + ">");
        }
    }

    private static MediaItem.FileInfo f(String name, long size, long mtime) {
        return new MediaItem.FileInfo(name, "/c/" + name, size, mtime, true);
    }

    private static List<String> names(List<MediaItem> items) {
        List<String> out = new ArrayList<>();
        for (MediaItem i : items) out.add(i.name);
        return out;
    }

    private static PlayerConfig cfg(String text) throws Exception {
        return PlayerConfig.load(new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)));
    }

    // ---------------------------------------------------------------- media types

    static void testMediaTypes() {
        eq(MediaType.VIDEO, MediaType.forName("a.MP4"));
        eq(MediaType.VIDEO, MediaType.forName("promo 1.mp4"));
        eq(MediaType.VIDEO, MediaType.forName("x.mkv"));
        eq(MediaType.IMAGE, MediaType.forName("promo.JPEG"));
        eq(MediaType.IMAGE, MediaType.forName("b.webp"));
        eq(null, MediaType.forName("notes.txt"));
        eq(null, MediaType.forName("noext"));
        eq(null, MediaType.forName("trailingdot."));
    }

    // ---------------------------------------------------------------- playlist

    static void testIgnoresPartialHiddenAndOther() {
        List<MediaItem.FileInfo> in = Arrays.asList(
            f("video.mp4", 100, 1), f("upload.mp4.tmp", 100, 2), f(".hidden.mp4", 100, 3),
            f("readme.txt", 10, 4), f("empty.mp4", 0, 5),
            new MediaItem.FileInfo("folder.mp4", "/c/folder.mp4", 4096, 6, false));
        eq(Arrays.asList("video.mp4"), names(Playlist.build(in, PlayerConfig.defaults())));
    }

    static void testSortByNameIsCaseInsensitive() {
        List<MediaItem.FileInfo> in = Arrays.asList(f("b.mp4", 1, 1), f("A.jpg", 1, 2), f("c.png", 1, 3));
        eq(Arrays.asList("A.jpg", "b.mp4", "c.png"), names(Playlist.build(in, PlayerConfig.defaults())));
    }

    static void testSortNewestOldest() throws Exception {
        List<MediaItem.FileInfo> in = Arrays.asList(f("a.mp4", 1, 10), f("b.mp4", 1, 30), f("c.mp4", 1, 20));
        eq(Arrays.asList("b.mp4", "c.mp4", "a.mp4"), names(Playlist.build(in, cfg("order=newest"))));
        eq(Arrays.asList("a.mp4", "c.mp4", "b.mp4"), names(Playlist.build(in, cfg("order=oldest"))));
    }

    static void testPlayLatestOnly() throws Exception {
        List<MediaItem.FileInfo> in = Arrays.asList(f("old.mp4", 1, 10), f("new.mp4", 1, 30), f("img.jpg", 1, 20));
        eq(Arrays.asList("new.mp4"), names(Playlist.build(in, cfg("play=latest"))));
    }

    static void testMixedSlideshowKeepsAll() {
        List<MediaItem.FileInfo> in = Arrays.asList(f("1.jpg", 1, 1), f("2.mp4", 1, 2), f("3.png", 1, 3));
        List<MediaItem> p = Playlist.build(in, PlayerConfig.defaults());
        eq(3, p.size());
        eq(MediaType.IMAGE, p.get(0).type);
        eq(MediaType.VIDEO, p.get(1).type);
    }

    static void testEmptyAndNull() {
        eq(0, Playlist.build(null, PlayerConfig.defaults()).size());
        eq(0, Playlist.build(new ArrayList<MediaItem.FileInfo>(), PlayerConfig.defaults()).size());
    }

    static void testSignatureChangesWhenFileReplaced() {
        PlayerConfig c = PlayerConfig.defaults();
        String a = Playlist.signature(Playlist.build(Arrays.asList(f("v.mp4", 100, 1)), c));
        String same = Playlist.signature(Playlist.build(Arrays.asList(f("v.mp4", 100, 1)), c));
        String replaced = Playlist.signature(Playlist.build(Arrays.asList(f("v.mp4", 100, 2)), c));
        String added = Playlist.signature(Playlist.build(Arrays.asList(f("v.mp4", 100, 1), f("w.mp4", 5, 1)), c));
        eq(a, same);
        check(!a.equals(replaced), "replacing a file must change the signature");
        check(!a.equals(added), "adding a file must change the signature");
    }

    // ---------------------------------------------------------------- config

    static void testConfigDefaults() throws Exception {
        PlayerConfig c = cfg("");
        eq(0, c.rotation);
        eq(10, c.imageSeconds);
        eq("name", c.order);
        eq("all", c.play);
        eq("fit", c.scale);
        eq(100, c.volume);
        eq(true, c.showIdleInfo);
    }

    static void testConfigValues() throws Exception {
        PlayerConfig c = cfg("rotation=270\nimage_seconds=5\norder=NEWEST\nplay=latest\nscale=fill\nvolume=0\nshow_idle_info=false\n");
        eq(270, c.rotation);
        eq(5, c.imageSeconds);
        eq("newest", c.order);
        eq("latest", c.play);
        eq("fill", c.scale);
        eq(0, c.volume);
        eq(false, c.showIdleInfo);
    }

    static void testConfigInvalidFallsBack() throws Exception {
        PlayerConfig c = cfg("rotation=45\nimage_seconds=0\norder=random\nscale=zoom\nvolume=150\nplay=x\n");
        eq(0, c.rotation);
        eq(10, c.imageSeconds);
        eq("name", c.order);
        eq("fit", c.scale);
        eq(100, c.volume);
        eq("all", c.play);
        eq(10, cfg("image_seconds=abc").imageSeconds);
    }

    static void testConfigSignature() throws Exception {
        check(!cfg("rotation=90").signature().equals(cfg("").signature()), "rotation must change signature");
        eq(cfg("").signature(), PlayerConfig.defaults().signature());
    }

    // ---------------------------------------------------------------- status

    static void testStatusJsonEscapingAndFields() {
        Status s = new Status();
        s.appVersion = "1.0.0";
        s.state = "playing";
        s.current = new MediaItem("my \"ad\".mp4", "/sdcard/x/my \"ad\".mp4", MediaType.VIDEO, 123, 1);
        s.currentStartedAt = 1700000000000L;
        s.playlist = new ArrayList<>(Arrays.asList(s.current));
        s.heartbeat = 1700000000000L;
        s.addError(1700000000000L, "bad\nline");
        String j = s.toJson();
        check(j.contains("\"state\": \"playing\""), j);
        check(j.contains("\"name\": \"my \\\"ad\\\".mp4\""), j);
        check(j.contains("\"type\": \"video\""), j);
        check(j.contains("\"size\": 123"), j);
        check(j.contains("bad\\nline"), j);
        check(j.contains("\"heartbeat_ms\": 1700000000000"), j);
    }

    static void testStatusIdle() {
        Status s = new Status();
        s.state = "idle";
        check(s.toJson().contains("\"current\": null"), s.toJson());
    }

    static void testErrorsCapped() {
        Status s = new Status();
        for (int i = 0; i < 50; i++) s.addError(1, "e" + i);
        eq(20, s.errors.size());
        check(s.errors.get(19).endsWith("e49"), s.errors.get(19));
    }
}
