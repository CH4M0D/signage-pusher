package com.signage.player;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;

/**
 * Brings the player back if its process was killed (low memory, a crash in the video
 * decoder): an alarm fires every minute and restarts the player when it isn't running.
 *
 * Someone doing maintenance (5x Back opens Settings) gets 10 minutes before the player
 * takes the screen back.
 */
public class Watchdog extends BroadcastReceiver {
    private static final long INTERVAL_MS = 60_000;
    static final long MAINTENANCE_GRACE_MS = 10 * 60_000;

    /** Set by MainActivity. Both reset to defaults when the process restarts. */
    static volatile boolean playerVisible;
    static volatile long playerLeftAt;    // uptime when the player was last hidden; 0 = never shown in this process

    public static void schedule(Context context) {
        AlarmManager am = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        am.setRepeating(AlarmManager.ELAPSED_REALTIME, SystemClock.elapsedRealtime() + INTERVAL_MS,
            INTERVAL_MS, pending(context));
    }

    private static PendingIntent pending(Context context) {
        Intent i = new Intent(context, Watchdog.class);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getBroadcast(context, 0, i, flags);
    }

    /** Whether the watchdog should bring the player to the front. Pure logic, for clarity. */
    static boolean shouldRestart(boolean visible, long leftAt, long now) {
        if (visible) return false;
        if (leftAt == 0) return true;                       // process was dead: player never shown since
        return now - leftAt > MAINTENANCE_GRACE_MS;         // hidden for too long
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (shouldRestart(playerVisible, playerLeftAt, SystemClock.uptimeMillis())) {
            Log.i("SignagePlayer", "watchdog: starting player");
            Intent start = new Intent(context, MainActivity.class);
            start.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
            context.startActivity(start);
        }
    }
}
