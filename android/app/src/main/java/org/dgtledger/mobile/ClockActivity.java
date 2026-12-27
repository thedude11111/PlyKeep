package org.dgtledger.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;
import static org.dgtledger.mobile.ChessClock.Phase.*;

/** Optional table clock. Time and button presses never affect a recorded game. */
public final class ClockActivity extends Activity {
    private static final int FOREST = 0xff123e32, GREEN = 0xff234f42, PAPER = 0xfff6f5f0;
    private static final int INK = 0xff192e28, MINT = 0xffe1ede5, GOLD = 0xffffd590;
    private static final int RUST = 0xff7e320a;
    private static final int[][] PRESETS = {{1, 0}, {3, 2}, {5, 0}, {10, 5}, {15, 10}, {90, 30}};

    private SharedPreferences state;
    private String boot;
    private ChessClock clock;
    private boolean whiteAtTop;
    private LinearLayout table;
    private Face top, bottom;
    private Button play, swap, reset, configure;
    private TextView summary;
    private AlertDialog openDialog;
    private EditText[] visibleFields;
    private String[] pendingInputs;
    private final Runnable redraw = this::redraw;

    static boolean running(Context context) {
        SharedPreferences state = context.getSharedPreferences("table-clock-v1", MODE_PRIVATE);
        // Off screen there is no redraw to save a flag. Check the same deadline as
        // onResume without rewriting the players' checkpoint on every status poll.
        return RUNNING.name().equals(state.getString("phase", "READY"))
                && restoreClock(state, bootId(context), SystemClock.elapsedRealtime()).phase() == RUNNING;
    }

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        setTitle("Manual clock");
        state = getSharedPreferences("table-clock-v1", MODE_PRIVATE);
        boot = bootId(this);
        if (saved != null) pendingInputs = saved.getStringArray("inputs");

        table = new LinearLayout(this);
        table.setOrientation(LinearLayout.VERTICAL);
        table.setBackgroundColor(FOREST);
        table.setLayoutDirection(View.LAYOUT_DIRECTION_LTR);
        // A second finger must not press the other side as the first tap switches turns.
        table.setMotionEventSplittingEnabled(false);
        top = new Face();
        top.setRotation(180);
        bottom = new Face();
        table.addView(top, weighted(false, 1));
        summary = label(this, 15);
        summary.setTextColor(MINT);
        table.addView(summary, MATCH_PARENT, dp(32));

        LinearLayout controls = new LinearLayout(this);
        controls.addView(button("Back", v -> finish()), control(1));
        swap = button("Swap", v -> {
            whiteAtTop = !whiteAtTop;
            changed();
        });
        swap.setContentDescription("Swap White and Black sides");
        controls.addView(swap, control(1));
        play = button("Start", v -> {
            long now = SystemClock.elapsedRealtime();
            if (clock.phase() == RUNNING) clock.pause(now);
            else clock.start(now);
            changed();
        });
        play.setBackground(panel(GOLD, 16));
        play.setTextColor(INK);
        controls.addView(play, control(1.5f));
        configure = button("Time", v -> settings(null));
        configure.setContentDescription("Set time and increment");
        controls.addView(configure, control(1));
        reset = button("Reset", v -> confirmReset());
        controls.addView(reset, control(1));
        LinearLayout.LayoutParams row = new LinearLayout.LayoutParams(MATCH_PARENT, dp(48));
        row.bottomMargin = dp(10);
        table.addView(controls, row);
        table.addView(bottom, weighted(false, 1));
        setContentView(table);
        fitTable();
    }

    private static String bootId(Context context) {
        // If a device restricts BOOT_COUNT, resume automatically only inside this process.
        try {
            int n = Settings.Global.getInt(context.getContentResolver(), Settings.Global.BOOT_COUNT, -1);
            if (n >= 0) return "boot-" + n;
        } catch (SecurityException ignored) { }
        return "process-" + android.os.Process.getStartElapsedRealtime();
    }

    private void save() {
        state.edit().putString("boot", boot).putBoolean("whiteAtTop", whiteAtTop)
                .putInt("base", clock.baseSeconds).putInt("increment", clock.incrementSeconds)
                .putString("phase", clock.phase().name()).putInt("presses", clock.presses())
                .putLong("whiteMs", clock.remaining(true)).putLong("blackMs", clock.remaining(false))
                .putLong("at", clock.measuredAt()).putBoolean("interrupted", clock.interrupted()).apply();
    }

    static ChessClock restoreClock(SharedPreferences state, String boot, long now) {
        int base = state.getInt("base", 600), increment = state.getInt("increment", 5);
        return ChessClock.restore(base, increment,
                state.getLong("whiteMs", base * 1000L), state.getLong("blackMs", base * 1000L),
                state.getInt("presses", 0), ChessClock.Phase.valueOf(state.getString("phase", "READY")),
                state.getLong("at", 0), state.getBoolean("interrupted", false),
                boot.equals(state.getString("boot", "")), now);
    }

    @Override protected void onResume() {
        super.onResume();
        // A notification can open a new copy of the app above this activity.
        // Always resume from the most recent transition, even when returning via Back.
        whiteAtTop = state.getBoolean("whiteAtTop", false);
        clock = restoreClock(state, boot, SystemClock.elapsedRealtime());
        changed();
        if (pendingInputs != null) {
            settings(pendingInputs);
            pendingInputs = null;
        }
    }

    @Override protected void onPause() {
        table.removeCallbacks(redraw);
        table.setKeepScreenOn(false);
        clock.tick(SystemClock.elapsedRealtime());
        save();
        super.onPause();
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (visibleFields != null && openDialog != null && openDialog.isShowing()) {
            out.putStringArray("inputs", new String[]{
                    visibleFields[0].getText().toString(), visibleFields[1].getText().toString(),
                    visibleFields[2].getText().toString()});
        }
    }

    @Override protected void onDestroy() {
        if (openDialog != null) openDialog.dismiss();
        super.onDestroy();
    }

    private void changed() {
        table.removeCallbacks(redraw);
        clock.tick(SystemClock.elapsedRealtime());
        save();
        boolean running = clock.phase() == RUNNING;
        boolean ready = clock.phase() == READY;
        boolean flagged = clock.phase() == FLAGGED;
        table.setKeepScreenOn(running);
        play.setText(ready ? "Start" : running ? "Pause" : flagged ? "Ended" : "Resume");
        enable(play, !flagged);
        enable(swap, ready || clock.phase() == PAUSED);
        enable(reset, !ready && !running);
        enable(configure, ready);
        String timing = clock.baseSeconds % 60 == 0 ? clock.baseSeconds / 60 + " min"
                : ChessClock.display(clock.baseSeconds * 1000L);
        String mode = timing + " + " + clock.incrementSeconds + " s";
        if (clock.interrupted()) summary.setText("Clock interrupted   ·   Paused at last save");
        else if (flagged) summary.setText((clock.whiteTurn() ? "White" : "Black") + " ran out of time");
        else if (running) summary.setText(mode + "   ·   Keeps running when you leave");
        else summary.setText((ready ? "Manual clock" : "Paused") + "   ·   " + mode);
        top.bind(whiteAtTop);
        bottom.bind(!whiteAtTop);
        showTimes();
    }

    private void redraw() {
        clock.tick(SystemClock.elapsedRealtime());
        if (clock.phase() == RUNNING) showTimes();
        else changed();
    }

    private void showTimes() {
        top.showTime();
        bottom.showTime();
        if (clock.phase() == RUNNING) table.postDelayed(redraw, clock.nextDisplayMs());
    }

    private final class Face extends LinearLayout {
        private final TextView player, digits, hint;
        private boolean white;

        Face() {
            super(ClockActivity.this);
            boolean shortScreen = getResources().getConfiguration().screenHeightDp < 480;
            setOrientation(shortScreen ? HORIZONTAL : VERTICAL);
            setPadding(dp(12), dp(6), dp(12), dp(6));
            setSoundEffectsEnabled(false);
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_YES);
            player = label(getContext(), 18);
            player.setLetterSpacing(0.08f);
            digits = label(getContext(), 178);
            digits.setFontFeatureSettings("tnum");
            digits.setLetterSpacing(-0.035f);
            hint = label(getContext(), 17);
            if (!shortScreen) {
                player.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.BOTTOM);
                hint.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.TOP);
            }
            addView(player, weighted(shortScreen, 22));
            addView(digits, weighted(shortScreen, 56));
            addView(hint, weighted(shortScreen, 22));
            for (int i = 0; i < getChildCount(); i++) {
                getChildAt(i).setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            }
            setOnClickListener(v -> {
                clock.press(white, SystemClock.elapsedRealtime());
                changed();
            });
        }

        void bind(boolean white) {
            this.white = white;
            boolean turn = clock.whiteTurn() == white;
            boolean active = turn && clock.phase() == RUNNING;
            boolean lost = turn && clock.phase() == FLAGGED;
            setEnabled(active);
            setClickable(active);
            setFocusable(active);
            int fg = active ? PAPER : lost ? RUST : INK;
            setBackground(panel(active ? GREEN : lost ? GOLD : white ? PAPER : MINT, 24));
            player.setTextColor(active ? GOLD : fg);
            digits.setTextColor(fg);
            hint.setTextColor(active ? GOLD : fg);
            int move = 1 + (clock.presses() + (white ? 1 : 0)) / 2;
            String color = white ? "WHITE" : "BLACK";
            player.setText(clock.phase() == READY ? color : color + "   ·   MOVE " + move);
            if (clock.phase() == READY) hint.setText(white ? "White starts" : "Waiting for White");
            else if (clock.phase() == FLAGGED) hint.setText(lost ? "Time is up" : "Clock stopped");
            else if (clock.phase() == PAUSED) hint.setText(turn ? "Your turn on resume" : "Paused");
            else hint.setText(active ? "Tap after your move" : "Waiting");
        }

        void showTime() {
            String value = ChessClock.display(clock.remaining(white));
            if (!TextUtils.equals(digits.getText(), value)) digits.setText(value);
        }

        @Override public void onInitializeAccessibilityNodeInfo(AccessibilityNodeInfo info) {
            super.onInitializeAccessibilityNodeInfo(info);
            info.setClassName(Button.class.getName());
            info.setContentDescription(player.getText() + ", " + digits.getText() + ", " + hint.getText());
        }
    }

    private void confirmReset() {
        if (clock.phase() == RUNNING || clock.phase() == READY) return;
        openDialog = new AlertDialog.Builder(this, android.R.style.Theme_Material_Light_Dialog_Alert)
                .setTitle("Reset both clocks?")
                .setMessage("Both players will start again with the same time. Your recorded game stays intact.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Reset", (dialog, which) -> {
                    if (clock.phase() == RUNNING) return;
                    clock = new ChessClock(clock.baseSeconds, clock.incrementSeconds);
                    changed();
                }).show();
    }

    private void settings(String[] saved) {
        if (clock.phase() != READY) return;
        AlertDialog.Builder builder = new AlertDialog.Builder(this, android.R.style.Theme_Material_Light_Dialog_Alert);
        Context context = builder.getContext();
        ScrollView scroll = new ScrollView(context);
        LinearLayout body = new LinearLayout(context);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(16), dp(12), dp(16), dp(8));
        scroll.addView(body);
        TextView help = new TextView(context);
        help.setTextColor(INK);
        help.setText("Choose minutes per side and seconds added after each move.");
        help.setPadding(dp(6), 0, dp(6), dp(12));
        body.addView(help);
        LinearLayout inputs = new LinearLayout(context);
        EditText[] fields = new EditText[3];
        String[] labels = {"Minutes", "Seconds", "Added (s)"};
        int[] values = {clock.baseSeconds / 60, clock.baseSeconds % 60, clock.incrementSeconds};
        for (int i = 0; i < fields.length; i++) {
            LinearLayout column = new LinearLayout(context);
            column.setOrientation(LinearLayout.VERTICAL);
            TextView label = label(context, 14);
            label.setText(labels[i]);
            label.setTextColor(GREEN);
            column.addView(label, MATCH_PARENT, dp(26));
            EditText input = new EditText(context);
            fields[i] = input;
            input.setContentDescription(i == 2 ? "Seconds added per move" : labels[i] + " per side");
            input.setGravity(Gravity.CENTER);
            input.setInputType(InputType.TYPE_CLASS_NUMBER);
            input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(5)});
            input.setText(saved != null ? saved[i] : Integer.toString(values[i]));
            input.setSelectAllOnFocus(true);
            column.addView(input, MATCH_PARENT, WRAP_CONTENT);
            inputs.addView(column, weighted(true, 1));
        }
        for (int i = 0; i < PRESETS.length; i += 3) {
            LinearLayout row = new LinearLayout(context);
            for (int j = i; j < i + 3; j++) {
                int[] choice = PRESETS[j];
                Button preset = button(choice[0] + " + " + choice[1], v -> {
                    fields[0].setText(Integer.toString(choice[0]));
                    fields[1].setText("0");
                    fields[2].setText(Integer.toString(choice[1]));
                });
                preset.setContentDescription(choice[0] + " minutes and " + choice[1] + " seconds added per move");
                LinearLayout.LayoutParams cell = weighted(true, 1);
                cell.setMargins(dp(2), dp(2), dp(2), dp(2));
                row.addView(preset, cell);
            }
            body.addView(row, MATCH_PARENT, dp(52));
        }
        inputs.setPadding(0, dp(12), 0, 0);
        body.addView(inputs);
        AlertDialog dialog = builder.setTitle("Time control").setView(scroll)
                .setNegativeButton("Cancel", null).setPositiveButton("Apply", null).create();
        openDialog = dialog;
        visibleFields = fields;
        dialog.setOnDismissListener(ignored -> {
            if (visibleFields == fields) visibleFields = null;
        });
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE)
                .setOnClickListener(v -> {
                    if (clock.phase() != READY) {
                        dialog.dismiss();
                        return;
                    }
                    int minutes = number(fields[0]), seconds = number(fields[1]), increment = number(fields[2]);
                    int total = minutes * 60 + seconds;
                    if (minutes < 0 || minutes > ChessClock.MAX_MINUTES) {
                        error(fields[0], "Use 0 to 240 minutes");
                    } else if (seconds < 0 || seconds > 59) {
                        error(fields[1], "Use 0 to 59 seconds");
                    } else if (total < 1 || total > ChessClock.MAX_MINUTES * 60) {
                        error(fields[0], "Set 1 second to 240 minutes total");
                    } else if (increment < 0 || increment > ChessClock.MAX_INCREMENT) {
                        error(fields[2], "Add 0 to 180 seconds per move");
                    } else {
                        clock = new ChessClock(total, increment);
                        changed();
                        dialog.dismiss();
                    }
                }));
        dialog.show();
    }

    private int number(EditText field) {
        try { return Integer.parseInt(field.getText().toString()); }
        catch (NumberFormatException bad) { return -1; }
    }

    private void error(EditText field, String message) {
        field.requestFocus();
        field.setError(message);
    }

    @SuppressWarnings("deprecation") // Explicit edge-to-edge opt-in for Android 11 through 14.
    private void fitTable() {
        Window window = getWindow();
        window.setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(FOREST));
        int gap = dp(10);
        table.setPadding(gap, gap, gap, gap);
        if (Build.VERSION.SDK_INT >= 30) {
            if (Build.VERSION.SDK_INT < 35) window.setDecorFitsSystemWindows(false);
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                controller.setSystemBarsAppearance(0, WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
            }
            table.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                v.setPadding(gap + bars.left, gap + bars.top, gap + bars.right, gap + bars.bottom);
                return insets;
            });
            table.requestApplyInsets();
        }
    }

    private LinearLayout.LayoutParams control(float weight) {
        LinearLayout.LayoutParams cell = weighted(true, weight);
        cell.setMargins(dp(2), 0, dp(2), 0);
        return cell;
    }

    private LinearLayout.LayoutParams weighted(boolean horizontal, float weight) {
        return new LinearLayout.LayoutParams(horizontal ? 0 : MATCH_PARENT,
                horizontal ? MATCH_PARENT : 0, weight);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private RippleDrawable panel(int color, int radius) {
        GradientDrawable fill = new GradientDrawable();
        fill.setColor(color);
        fill.setCornerRadius(dp(radius));
        return new RippleDrawable(ColorStateList.valueOf(0x32ffffff), fill, null);
    }

    private void style(TextView view, int maxSp) {
        view.setGravity(Gravity.CENTER);
        view.setIncludeFontPadding(false);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setHorizontallyScrolling(false);
        view.setMaxLines(1);
        view.setAutoSizeTextTypeUniformWithConfiguration(10, maxSp, 1, TypedValue.COMPLEX_UNIT_SP);
    }

    private TextView label(Context context, int maxSp) {
        TextView text = new TextView(context);
        style(text, maxSp);
        return text;
    }

    private Button button(String title, View.OnClickListener action) {
        Button button = new Button(this);
        button.setAllCaps(false);
        style(button, 16);
        button.setText(title);
        button.setTextColor(PAPER);
        button.setMinWidth(0);
        button.setMinHeight(0);
        button.setBackgroundTintList(null);
        button.setBackground(panel(GREEN, 14));
        button.setStateListAnimator(null);
        button.setPadding(dp(4), 0, dp(4), 0);
        button.setOnClickListener(action);
        return button;
    }

    private void enable(Button button, boolean enabled) {
        button.setEnabled(enabled);
        button.setAlpha(enabled ? 1f : 0.48f);
    }
}
