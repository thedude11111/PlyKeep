package org.dgtledger.mobile;

import android.graphics.Insets;
import android.os.Build;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;

import com.journeyapps.barcodescanner.CaptureActivity;
import com.journeyapps.barcodescanner.DecoratedBarcodeView;

/** Keep a one-use code out of recent-app thumbnails and the prompt clear of navigation. */
public final class PairingActivity extends CaptureActivity {
    @Override protected DecoratedBarcodeView initializeContent() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        DecoratedBarcodeView scanner = super.initializeContent();
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            View content = findViewById(android.R.id.content);
            content.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets bars = insets.getInsetsIgnoringVisibility(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED;
            });
            content.requestApplyInsets();
        }
        return scanner;
    }
}
