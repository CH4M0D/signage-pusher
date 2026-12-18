package com.signage.player.core;

/** One playable file in the content folder. */
public final class MediaItem {
    public final String name;
    public final String path;
    public final MediaType type;
    public final long size;
    public final long lastModified;

    public MediaItem(String name, String path, MediaType type, long size, long lastModified) {
        this.name = name;
        this.path = path;
        this.type = type;
        this.size = size;
        this.lastModified = lastModified;
    }

    /** Plain description of a file as seen in a directory listing. */
    public static final class FileInfo {
        public final String name;
        public final String path;
        public final long size;
        public final long lastModified;
        public final boolean isFile;

        public FileInfo(String name, String path, long size, long lastModified, boolean isFile) {
            this.name = name;
            this.path = path;
            this.size = size;
            this.lastModified = lastModified;
            this.isFile = isFile;
        }
    }
}
