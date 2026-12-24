package cn.mobilelab.touch;

import android.app.Instrumentation;
import android.app.UiAutomation;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import static android.view.MotionEvent.*;

/** No service, launcher or persistent permission. One two-contact stroke per test. */
public final class Pinch extends Instrumentation {
    private Bundle args;
    private UiAutomation ui;
    private long down;
    private int[] points;
    private int ms;
    private static void check(boolean ok) {
        if (!ok) throw new IllegalStateException("unconfirmed gesture");
    }
    public void onCreate(Bundle options) { args=options; start(); }
    private void focus() {
        AccessibilityNodeInfo root=ui.getRootInActiveWindow();
        check(root!=null && args.getString("subject").equals(String.valueOf(root.getPackageName())));
    }
    private void awaitSubject() {
        long until=SystemClock.uptimeMillis()+1800;
        while(SystemClock.uptimeMillis()<until){
            AccessibilityNodeInfo root=ui.getRootInActiveWindow();
            if(root!=null){
                check(args.getString("subject").equals(String.valueOf(root.getPackageName())));
                return;
            }
            SystemClock.sleep(60);
        }
        throw new IllegalStateException("no target before DOWN");
    }
    private void emit(int action,int n,float progress) {
        focus();
        PointerProperties[] keys=new PointerProperties[n];
        PointerCoords[] coords=new PointerCoords[n];
        for(int i=0;i<n;i++) {
            PointerProperties key=keys[i]=new PointerProperties();
            key.id=i; key.toolType=TOOL_TYPE_FINGER;
            PointerCoords p=coords[i]=new PointerCoords();
            int j=4*i;
            p.x=points[j]+(points[j+2]-points[j])*progress;
            p.y=points[j+1]+(points[j+3]-points[j+1])*progress;
            p.pressure=1;p.size=.05f;
        }
        long now=SystemClock.uptimeMillis();
        if(action==ACTION_DOWN)down=now;
        MotionEvent e=MotionEvent.obtain(down,now,action,n,keys,coords,0,0,1,1,0,0,InputDevice.SOURCE_TOUCHSCREEN,0);
        try {check(ui.injectInputEvent(e,true));} finally {e.recycle();}
    }
    @Override public void onStart() {
        Bundle out=new Bundle();
        try {
            String[] raw=args.getString("points").split(",");
            check(raw.length==8);
            points=new int[8];
            for(int i=0;i<8;i++){
                points[i]=Integer.parseInt(raw[i]);
                check(points[i]>0 && points[i]<=16384);
            }
            ms=Integer.parseInt(args.getString("ms"));
            check(ms>=100 && ms<=2500);
            ui=getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
            awaitSubject();
            emit(ACTION_DOWN,1,0);
            emit(ACTION_POINTER_DOWN | (1<<ACTION_POINTER_INDEX_SHIFT),2,0);
            int count=Math.min(48,Math.max(8,ms/25));
            for(int i=1;i<=count;i++){
                SystemClock.sleep(Math.max(0,down+i*ms/count-SystemClock.uptimeMillis()));
                emit(ACTION_MOVE,2,(float)i/count);
            }
            emit(ACTION_POINTER_UP | (1<<ACTION_POINTER_INDEX_SHIFT),2,1);
            emit(ACTION_UP,1,1);
            out.putString("gesture","pinch_sent");
            finish(-1,out);
        } catch(RuntimeException e) {
            out.putString("gesture",(down==0?"not_sent_":"uncertain_")+e.getClass().getSimpleName());
            finish(0,out);
        }
    }
}
