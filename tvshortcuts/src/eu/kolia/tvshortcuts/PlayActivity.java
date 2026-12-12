package eu.kolia.tvshortcuts;
import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
public class PlayActivity extends Activity {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        Intent i = getPackageManager().getLaunchIntentForPackage("com.android.vending");
        if (i != null) startActivity(i);
        finish();
    }
}
