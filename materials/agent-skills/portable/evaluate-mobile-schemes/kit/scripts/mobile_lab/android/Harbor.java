package cn.lab.harbor;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONObject;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** Small offline product. The auditor never tells the activity which path to take. */
public final class Harbor extends Activity {
    private final String run = UUID.randomUUID().toString();
    private int seq, cash = 1000, ai, player, units = 2, roster, recalls, shipments, delivered;
    private int save, failed, loaded, tick;
    private boolean pending, overlay, power = true, selected, retry;
    private String page = "港区", site = "empty", message = "港区已就绪";
    private String worker = "ready", surface = "ready";
    private LinearLayout box;
    private ScrollView scroll;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setBackgroundColor(Color.rgb(241, 247, 245));
        box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p = dp(16);
        box.setPadding(p, dp(40), p, dp(48));
        scroll.addView(box);
        setContentView(scroll);
        render();
    }

    private int dp(int d) { return (int)(d * getResources().getDisplayMetrics().density); }

    private void label(String value, int size) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setPadding(dp(5), dp(4), dp(5), dp(6));
        view.setTextColor(Color.rgb(17, 54, 58));
        box.addView(view);
    }

    private void action(String title, Runnable update) {
        Button b = new Button(this);
        b.setAllCaps(false);
        b.setText(title);
        b.setTextSize(16);
        b.setTextColor(Color.WHITE);
        b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(Color.rgb(12, 95, 100)));
        b.setOnClickListener(v -> {
            update.run();
            render();
        });
        box.addView(b, new LinearLayout.LayoutParams(-1, dp(48)));
    }

    private void jump(String dest) {
        action(dest, () -> {
            page = dest;
            message = "当前区域 · " + dest;
            scroll.scrollTo(0, 0);
        });
    }

    private void deploy() {
        if (!pending || player != 0) { message = "没有可用的待部署项目"; return; }
        pending = false;
        player++;
        site = "legal";
        message = "玩家风机并网 · 已开放泵房";
    }

    private android.util.AtomicFile storage() {
        return new android.util.AtomicFile(new java.io.File(getFilesDir(), "save-" + run));
    }
    private void writeVersion(boolean injectFailure) {
        android.util.AtomicFile store = storage();
        FileOutputStream out = null;
        loaded = 0;
        try {
            out = store.startWrite();
            out.write(String.valueOf(save+1).getBytes(StandardCharsets.UTF_8));
            out.getFD().sync();
            if (injectFailure) throw new java.io.IOException("Interruption before commit");
            store.finishWrite(out);
            save++;
            message = "已写入 #" + save;
        } catch (java.io.IOException failure) {
            if (out != null) store.failWrite(out);
            failed++;
            message = "写失败，未提交";
        }
    }
    private void loadVersion() {
        try {
            loaded = Integer.parseInt(new String(storage().readFully(),StandardCharsets.UTF_8));
            message = "读取版本 #" + loaded;
        } catch (java.io.IOException | NumberFormatException err) {
            loaded = 0;
            message = "没有存档";
        }
    }

    private void render() {
        if ("ready".equals(worker)) tick++;
        box.removeAllViews();
        label("港湾工坊    /    " + page, 22);
        label("余额 " + cash + "     玩家风机 " + player + "     邻港风机 " + ai, 16);
        label((pending ? "风机待部署" : "当前无待部署项目") + "   ·   " + (power ? "供电正常" : "低电运行"), 14);
        label(message, 16);
        if ("港区".equals(page)) {
            action("订购风机 · 600", () -> {
                if (pending || cash < 600 || player != 0) { message = "本次无法订购"; return; }
                cash -= 600;
                pending = true;
                ai = 1;
                message = "邻港完成放置。请选择我方泊位";
            });
            if (pending) action("撤销订单", () -> { pending=false; cash+=600; message="已退回 600"; });
            jump("泊位地图");
            jump("货运");
            jump("编组");
            jump("运行维护");
            jump("诊断");
        } else if ("泊位地图".equals(page)) {
            label(overlay ? "视野层已开启 · 北岸可建 · 外海禁建" : "地块 A · 北岸       地块 B · 外海", 15);
            if (player > 0) label("北岸地块 A · 玩家风机已占用", 14);
            action("切换视野层", () -> { overlay = !overlay; message = "地图已更新"; });
            action("放置到外海", () -> message = pending ? "超出半径，保留待部署" : "请先订购");
            action("放置到北岸", this::deploy);
            action("自动选择空位", this::deploy);
            action("切换供电", () -> { power = !power; message = power ? "产速 100%" : "产速 45%"; });
        } else if ("货运".equals(page)) {
            label("请求 " + shipments + "     已交付 " + delivered + " 箱", 18);
            action("发运一箱", () -> {
                shipments++;
                if (shipments == 3) { retry = true; message = "航线中断，货物留港"; }
                else { delivered++; message = "已到港"; }
            });
            if (retry) action("补发留港货物", () -> { retry=false; delivered++; message="补发完成"; });
        } else if ("编组".equals(page)) {
            label("在役 " + units + "  已选 " + (selected ? units : 0) + "  船队 " + roster, 17);
            action("全选在役船", () -> { selected = true; message = "已选择"; });
            action("保存船队", () -> { roster = selected ? units : 0; message = "已编组 " + roster + " 艘"; });
            action("退役 1 号船", () -> { units=1; selected=false; message="1 号已退役"; });
            action("召回船队", () -> { recalls++; roster = Math.min(units, roster); message = "已召回 " + roster + " 艘"; });
        } else if ("运行维护".equals(page)) {
            label("显示 " + surface + "  作业 " + worker + "  周期 " + tick, 14);
            label("存档 " + save + "  失败 " + failed + "  载入 " + loaded, 14);
            action("保存进度", () -> writeVersion(false));
            action("模拟写入失败", () -> writeVersion(true));
            action("载入最近存档", this::loadVersion);
            action("切换显示故障", () -> surface = "ready".equals(surface) ? "failed" : "ready");
            action("切换作业故障", () -> worker = "ready".equals(worker) ? "failed" : "ready");
        } else {
            label("渲染 " + surface + "    进程 " + worker, 18);
            label("运行周期 " + tick, 16);
        }
        if (!"港区".equals(page)) jump("港区");
        journal();
    }

    private void journal() {
        try (FileOutputStream file=openFileOutput("truth.jsonl", MODE_APPEND)) {
            JSONObject value = new JSONObject()
                .put("run",run).put("seq",++seq).put("time",System.currentTimeMillis())
                .put("elapsed",SystemClock.elapsedRealtime()).put("page",page)
                .put("cash",cash).put("ai",ai).put("player",player).put("pending",pending)
                .put("site",site).put("overlay",overlay).put("power",power).put("units",units)
                .put("roster",roster).put("recalls",recalls).put("shipments",shipments)
                .put("delivered",delivered).put("save",save).put("failed",failed)
                .put("loaded",loaded).put("surface",surface).put("worker",worker).put("tick",tick);
            file.write((value.toString()+"\n").getBytes(StandardCharsets.UTF_8));
            file.getFD().sync();
        } catch (Exception error) {
            throw new IllegalStateException("Device journal unavailable", error);
        }
    }
}
