package cc.btmusic.sender;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.Spinner;
import android.widget.TextView;

import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.UUID;

public class MainActivity extends Activity {
    private static final UUID OPP_UUID = UUID.fromString("00001105-0000-1000-8000-00805f9b34fb");
    private static final int REQ_PICK = 1;
    private static final int REQ_PERM = 2;
    private static final int REQ_ENABLE = 3;

    private static final class Song {
        final Uri uri;
        final String name;
        final long size;
        final String type;
        String state = "";

        Song(Uri uri, String name, long size, String type) {
            this.uri = uri;
            this.name = name;
            this.size = size;
            this.type = type;
        }
    }

    private final List<Song> songs = new ArrayList<>();
    private final List<BluetoothDevice> devices = new ArrayList<>();
    private ArrayAdapter<String> songAdapter;
    private ArrayAdapter<String> deviceAdapter;
    private Spinner deviceSpinner;
    private TextView status;
    private ProgressBar fileBar;
    private ProgressBar totalBar;
    private Button addBtn, sendBtn, clearBtn, cancelBtn;
    private volatile boolean cancelled;
    private volatile BluetoothSocket socket;
    private Thread worker;
    private SharedPreferences prefs;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("btmusic", MODE_PRIVATE);
        buildUi();
        handleShare(getIntent());
        ensurePermission();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleShare(intent);
    }

    @Override
    protected void onResume() {
        super.onResume();
        loadDevices();
    }

    // ---------------- UI ----------------
    private void buildUi() {
        int pad = dp(16);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);
        root.setFitsSystemWindows(true);

        root.addView(label("Send to"));
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        deviceSpinner = new Spinner(this);
        deviceAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, new ArrayList<>());
        deviceSpinner.setAdapter(deviceAdapter);
        row.addView(deviceSpinner, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button pairBtn = new Button(this);
        pairBtn.setText("Pair new");
        pairBtn.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)));
        row.addView(pairBtn);
        root.addView(row);

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        addBtn = button("Add songs", v -> pickSongs());
        clearBtn = button("Clear", v -> {
            songs.clear();
            refreshList();
            status.setText("");
        });
        buttons.addView(addBtn, weight());
        buttons.addView(clearBtn, weight());
        root.addView(buttons);

        ListView list = new ListView(this);
        songAdapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, new ArrayList<>());
        list.setAdapter(songAdapter);
        list.setOnItemLongClickListener((p, v, pos, id) -> {
            if (worker == null && pos < songs.size()) {
                songs.remove(pos);
                refreshList();
            }
            return true;
        });
        root.addView(list, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        status = new TextView(this);
        status.setTextSize(15);
        status.setPadding(0, dp(8), 0, dp(4));
        root.addView(status);
        fileBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        fileBar.setMax(1000);
        root.addView(fileBar);
        totalBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        totalBar.setMax(1000);
        root.addView(totalBar);

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        sendBtn = button("Send to Cardputer", v -> startSend());
        cancelBtn = button("Cancel", v -> cancelSend());
        cancelBtn.setEnabled(false);
        actions.addView(sendBtn, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 2f));
        actions.addView(cancelBtn, weight());
        root.addView(actions);

        setContentView(root);
        refreshList();
    }

    private TextView label(String s) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    private Button button(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setOnClickListener(l);
        return b;
    }

    private LinearLayout.LayoutParams weight() {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void refreshList() {
        songAdapter.clear();
        if (songs.isEmpty()) {
            songAdapter.add("No songs yet. Tap Add songs, or share music to this app.");
        }
        long total = 0;
        for (Song s : songs) {
            total += Math.max(0, s.size);
            songAdapter.add((s.state.isEmpty() ? "" : s.state + "  ") + s.name + "  (" + human(s.size) + ")");
        }
        songAdapter.notifyDataSetChanged();
        boolean busy = worker != null;
        sendBtn.setEnabled(!busy && !songs.isEmpty());
        addBtn.setEnabled(!busy);
        clearBtn.setEnabled(!busy);
        if (!busy && !songs.isEmpty() && status.getText().length() == 0) {
            status.setText(songs.size() + " song(s), " + human(total));
        }
    }

    // ---------------- songs ----------------
    private void pickSongs() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("audio/*");
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(i, REQ_PICK);
    }

    @Override
    protected void onActivityResult(int req, int result, Intent data) {
        super.onActivityResult(req, result, data);
        if (req == REQ_PICK && result == RESULT_OK && data != null) {
            if (data.getClipData() != null) {
                for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                    addSong(data.getClipData().getItemAt(i).getUri());
                }
            } else if (data.getData() != null) {
                addSong(data.getData());
            }
            status.setText("");
            refreshList();
        } else if (req == REQ_ENABLE) {
            loadDevices();
        }
    }

    @SuppressWarnings("deprecation")
    private void handleShare(Intent intent) {
        if (intent == null) return;
        if (Intent.ACTION_SEND.equals(intent.getAction())) {
            Uri u = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (u != null) addSong(u);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> us = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (us != null) for (Uri u : us) addSong(u);
        } else {
            return;
        }
        status.setText("");
        refreshList();
    }

    private void addSong(Uri uri) {
        for (Song s : songs) if (s.uri.equals(uri)) return;
        ContentResolver cr = getContentResolver();
        String name = null;
        long size = -1;
        try (Cursor c = cr.query(uri, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                name = c.getString(0);
                if (!c.isNull(1)) size = c.getLong(1);
            }
        } catch (Exception ignored) {
        }
        if (name == null) name = uri.getLastPathSegment();
        if (name == null) name = "song";
        name = name.replace('/', '_');
        String type = cr.getType(uri);
        songs.add(new Song(uri, name, size, type == null ? "application/octet-stream" : type));
    }

    // ---------------- Bluetooth ----------------
    private boolean hasConnectPermission() {
        return Build.VERSION.SDK_INT < 31
                || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    private void ensurePermission() {
        if (!hasConnectPermission()) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT}, REQ_PERM);
        }
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] results) {
        super.onRequestPermissionsResult(req, perms, results);
        if (req == REQ_PERM) {
            if (hasConnectPermission()) loadDevices();
            else status.setText("Allow Nearby devices so the app can reach the Cardputer.");
        }
    }

    private BluetoothAdapter adapter() {
        BluetoothManager m = getSystemService(BluetoothManager.class);
        return m == null ? null : m.getAdapter();
    }

    @SuppressWarnings("MissingPermission")
    private void loadDevices() {
        if (deviceAdapter == null || !hasConnectPermission()) return;
        BluetoothAdapter a = adapter();
        devices.clear();
        deviceAdapter.clear();
        if (a == null) {
            deviceAdapter.add("No Bluetooth on this phone");
        } else if (!a.isEnabled()) {
            deviceAdapter.add("Bluetooth is off");
            try {
                startActivityForResult(new Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE), REQ_ENABLE);
            } catch (Exception ignored) {
            }
        } else {
            String last = prefs.getString("last_device", "");
            int pick = -1;
            for (BluetoothDevice d : a.getBondedDevices()) {
                devices.add(d);
                String n = d.getName() == null ? d.getAddress() : d.getName();
                deviceAdapter.add(n);
                if (d.getAddress().equals(last)) pick = devices.size() - 1;
                else if (pick < 0 && n.toLowerCase(Locale.ROOT).contains("cardputer")) pick = devices.size() - 1;
            }
            if (devices.isEmpty()) deviceAdapter.add("No paired devices. Tap Pair new.");
            deviceAdapter.notifyDataSetChanged();
            if (pick >= 0) deviceSpinner.setSelection(pick);
        }
        deviceAdapter.notifyDataSetChanged();
    }

    private void startSend() {
        if (!hasConnectPermission()) {
            ensurePermission();
            return;
        }
        int pos = deviceSpinner.getSelectedItemPosition();
        if (pos < 0 || pos >= devices.size()) {
            status.setText("Pair the Cardputer first: open BT Music on it, then tap Pair new.");
            return;
        }
        BluetoothDevice dev = devices.get(pos);
        prefs.edit().putString("last_device", dev.getAddress()).apply();
        cancelled = false;
        for (Song s : songs) s.state = "";
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        cancelBtn.setEnabled(true);
        worker = new Thread(() -> sendAll(dev), "obex-push");
        refreshList();
        worker.start();
    }

    private void cancelSend() {
        cancelled = true;
        BluetoothSocket s = socket;
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }
    }

    @SuppressWarnings("MissingPermission")
    private void sendAll(BluetoothDevice dev) {
        long totalBytes = 0;
        for (Song s : songs) totalBytes += Math.max(0, s.size);
        final long total = Math.max(1, totalBytes);
        String result;
        int ok = 0;
        try {
            ui("Connecting to " + dev.getName() + "...", 0, 0);
            BluetoothSocket sock = dev.createRfcommSocketToServiceRecord(OPP_UUID);
            socket = sock;
            sock.connect();
            ObexPush obex = new ObexPush(sock.getInputStream(), sock.getOutputStream());
            obex.connect();
            long doneBefore = 0;
            for (int i = 0; i < songs.size() && !cancelled; i++) {
                Song s = songs.get(i);
                final int idx = i;
                final long before = doneBefore;
                mark(s, "...");
                ui("Sending " + (i + 1) + "/" + songs.size() + ": " + s.name, 0, (int) (1000 * before / total));
                try (InputStream in = getContentResolver().openInputStream(s.uri)) {
                    if (in == null) throw new IOException("Can't open " + s.name);
                    final long[] lastUi = {0};
                    obex.put(s.name, s.type, s.size, in, sent -> {
                        long now = System.currentTimeMillis();
                        if (now - lastUi[0] > 150) {
                            lastUi[0] = now;
                            int f = s.size > 0 ? (int) (1000 * sent / s.size) : 0;
                            ui("Sending " + (idx + 1) + "/" + songs.size() + ": " + s.name + "  " + human(sent)
                                    + " / " + human(s.size), f, (int) (1000 * (before + sent) / total));
                        }
                        return !cancelled;
                    });
                    mark(s, "OK");
                    ok++;
                } catch (ObexPush.RejectedException e) {
                    mark(s, "NO");
                    if (i == 0) throw e;
                }
                doneBefore += Math.max(0, s.size);
            }
            if (!cancelled) obex.disconnect();
            result = cancelled ? "Cancelled. Sent " + ok + " of " + songs.size() + "."
                    : "Done. Sent " + ok + " of " + songs.size() + " to " + dev.getName() + ".";
        } catch (ObexPush.RejectedException e) {
            result = "The Cardputer refused the file. Is BT Music open and did you press Y?";
        } catch (IOException e) {
            result = cancelled ? "Cancelled. Sent " + ok + " of " + songs.size() + "."
                    : "Couldn't send: " + e.getMessage() + ". Open BT Music on the Cardputer and try again.";
        } catch (SecurityException e) {
            result = "Bluetooth permission missing.";
        } finally {
            BluetoothSocket s = socket;
            socket = null;
            if (s != null) {
                try {
                    s.close();
                } catch (IOException ignored) {
                }
            }
        }
        final String msg = result;
        final boolean allOk = ok == songs.size();
        runOnUiThread(() -> {
            worker = null;
            cancelBtn.setEnabled(false);
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            if (allOk) {
                fileBar.setProgress(1000);
                totalBar.setProgress(1000);
            }
            status.setText(msg);
            refreshList();
        });
    }

    private void mark(Song s, String state) {
        runOnUiThread(() -> {
            s.state = state;
            refreshList();
        });
    }

    private void ui(String text, int file, int all) {
        runOnUiThread(() -> {
            status.setText(text);
            fileBar.setProgress(file);
            totalBar.setProgress(all);
        });
    }

    private static String human(long n) {
        if (n < 0) return "?";
        if (n < 1024) return n + " B";
        if (n < 1024 * 1024) return String.format(Locale.ROOT, "%.1f KB", n / 1024.0);
        return String.format(Locale.ROOT, "%.1f MB", n / (1024.0 * 1024));
    }
}
