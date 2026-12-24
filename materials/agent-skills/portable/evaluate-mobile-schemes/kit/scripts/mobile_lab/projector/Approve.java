package cn.lab.projection;

import android.app.Activity;
import android.media.projection.MediaProjectionManager;
import android.content.Intent;
import android.os.Bundle;
import android.widget.TextView;

/** The OS chooser must be completed for one task before the host arms the surface. */
public final class Approve extends Activity {
    @Override public void onCreate(Bundle previous) {
        super.onCreate(previous);
        if (previous != null) return;
        Intent intent = getIntent();
        String target = intent.getStringExtra("target");
        String ticket = intent.getStringExtra("ticket");
        if (target == null || ticket == null || !ticket.matches("[0-9a-f]{48}")) {
            finish();
            return;
        }
        TextView description = new TextView(this);
        description.setText("仅分享本单应用 " + target + "，请勿选择整个屏幕。");
        setContentView(description);
        startActivityForResult(getSystemService(MediaProjectionManager.class).createScreenCaptureIntent(), 101);
    }

    @Override protected void onActivityResult(int id, int result, Intent permission) {
        super.onActivityResult(id, result, permission);
        if (result == RESULT_OK && id == 101 && permission != null) {
            startForegroundService(new Intent(this, Recorder.class)
                    .putExtra("projection", permission)
                    .putExtra("ticket", getIntent().getStringExtra("ticket"))
                    .putExtra("target", getIntent().getStringExtra("target")));
        }
        finishAndRemoveTask();
    }
}
