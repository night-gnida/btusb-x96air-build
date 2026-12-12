package eu.kolia.tvshortcuts;
import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
public class VancedActivity extends Activity {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        Intent i = getPackageManager().getLaunchIntentForPackage("com.vanced.android.youtube");
        if (i != null) startActivity(i);
        finish();
    }
}
