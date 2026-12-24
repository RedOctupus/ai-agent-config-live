package cn.lab.projection;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.media.projection.MediaProjectionManager;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.SystemClock;

import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/** Only a user-selected task. The virtual display has no consumer between recordings. */
public final class Recorder extends Service {
    private android.media.projection.MediaProjection projection;
    private VirtualDisplay window;
    private ImageReader reader;
    private volatile boolean closed, active, visible, initialized;
    private volatile String problem="";
    private String ticket, target;
    private HandlerThread worker;
    private Handler handler;
    private LocalServerSocket listener;
    private LocalSocket owner;
    private int width, height;
    private volatile long beat, lastFrame;
    private volatile Bitmap bitmap;
    private volatile Encoder encoder;
    private final Object mutex = new Object();
    private File movie;
    private String reason = "";

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public int onStartCommand(Intent request, int flags, int id) {
        if (request==null || projection!=null) return START_NOT_STICKY;
        NotificationManager notices = getSystemService(NotificationManager.class);
        notices.createNotificationChannel(new NotificationChannel("capture", "单应用取证", NotificationManager.IMPORTANCE_LOW));
        target=request.getStringExtra("target");
        ticket=request.getStringExtra("ticket");
        startForeground(1,new Notification.Builder(this,"capture")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("本单应用取证").setContentText(target).setOngoing(true).build(),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
        worker=new HandlerThread("capture");
        worker.start();
        handler=new Handler(worker.getLooper());
        Intent grant=request.getParcelableExtra("projection",Intent.class);
        projection=getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK,grant);
        projection.registerCallback(new android.media.projection.MediaProjection.Callback(){
            @Override public void onStop() { stopSelf(); }
            @Override public void onCapturedContentResize(int w, int h) {
                synchronized (mutex) {
                    int x=w&~1, y=h&~1;
                    if (active && (x!=width || y!=height)) detach("window resized");
                    width=x;
                    height=y;
                    initialized=(width>0 && height>0);
                }
            }
            @Override public void onCapturedContentVisibilityChanged(boolean shown) {
                visible=shown;
                if (!shown) detach("target backgrounded");
            }
        },handler);
        int dpi=getResources().getDisplayMetrics().densityDpi;
        width=getResources().getDisplayMetrics().widthPixels&~1;
        height=getResources().getDisplayMetrics().heightPixels&~1;
        window=projection.createVirtualDisplay("review-window",width,height,dpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,null,null,handler);
        movie=new File(getFilesDir(),"current.mp4");
        new Thread(this::serve,"review-transport").start();
        handler.post(new Runnable() {
            @Override public void run(){
                if (closed) return;
                if (active && SystemClock.elapsedRealtime()-beat>2500) detach("owner stopped");
                handler.postDelayed(this,120);
            }
        });
        handler.postDelayed(this::stopSelf,10800000L);
        return START_NOT_STICKY;
    }

    private void attach(boolean video) throws Exception {
        synchronized (mutex) {
            if (owner==null || active || reader!=null || encoder!=null || closed)
                throw new IllegalStateException("target visibility or prior recording unresolved");
            window.resize(width,height,getResources().getDisplayMetrics().densityDpi);
            reason="";
            problem="";
            bitmap=null;
            lastFrame=0;
            if (video) {
                if (movie.exists() && !movie.delete()) throw new IllegalStateException("stale file");
                encoder=new Encoder(movie,width,height,handler);
            }
            reader=ImageReader.newInstance(width,height,PixelFormat.RGBA_8888,3);
            reader.setOnImageAvailableListener(this::consume,handler);
            beat=SystemClock.elapsedRealtime();
            active=true;
            window.setSurface(reader.getSurface());
        }
    }

    // ImageReader.close invalidates even an acquired Image's direct buffer.
    // Keep the owner lock through the native copy and Image.close, as in detach.
    private void consume(ImageReader source) {
        synchronized (mutex) {
            if (!active || source!=reader || !visible) return;
            try (Image image=source.acquireLatestImage()) {
                if (image==null) return;
                Image.Plane plane=image.getPlanes()[0];
                int w=plane.getRowStride()/plane.getPixelStride();
                Bitmap buffer=Bitmap.createBitmap(w,image.getHeight(),Bitmap.Config.ARGB_8888);
                buffer.copyPixelsFromBuffer(plane.getBuffer());
                Bitmap current=Bitmap.createBitmap(buffer,0,0,image.getWidth(),image.getHeight());
                if (current!=buffer) buffer.recycle();
                bitmap=current;
                lastFrame=SystemClock.elapsedRealtime();
                if (encoder!=null) encoder.draw(current,lastFrame);
            } catch (Throwable e) {
                problem=e.toString();
                detach("frame unavailable");
            }
        }
    }

    private void detach(String why) {
        synchronized (mutex) {
            if (!active) return;
            active=false;
            reason=why;
            window.setSurface(null);
            bitmap=null;
            if (reader!=null) reader.close();
            reader=null;
            if (encoder!=null) encoder.end();
        }
    }

    private boolean watch(LocalSocket socket, BufferedReader input, OutputStream output) throws Exception {
        synchronized (mutex) {
            if (owner!=null || closed) return false;
            socket.setSoTimeout(0);
            output.write((new JSONObject().put("watch",true).put("target",target)
                         .put("partial",!active && encoder!=null).toString()+"\n")
                         .getBytes(StandardCharsets.UTF_8));
            output.flush();
            owner=socket;
        }
        // An EOF is a local revocation. Do not wait for another command from a stopped host.
        new Thread(()->{
            try { input.read(); } catch(Exception ignored) { }
            finally {
                synchronized(mutex) {
                    if (owner==socket) {
                        detach("owner disconnected");
                        owner=null;
                    }
                }
                try { socket.close(); } catch(Exception ignored) { }
            }
        },"recording-owner").start();
        return true;
    }

    private void serve() {
        try {
            listener=new LocalServerSocket("review_"+ticket);
            while (!closed) {
                LocalSocket connection=listener.accept();
                boolean retained=false;
                try {
                    connection.setSoTimeout(3500);
                    BufferedReader input=new BufferedReader(new InputStreamReader(
                            connection.getInputStream(), StandardCharsets.UTF_8));
                    String line=input.readLine();
                    if (line==null || !line.startsWith(ticket+" ")) continue;
                    String command=line.substring(ticket.length()+1);
                    OutputStream output=connection.getOutputStream();
                    try {
                        if (command.equals("watch")) {
                            retained=watch(connection,input,output);
                            if (!retained) output.write("{\"error\":\"prior owner\"}\n".getBytes(StandardCharsets.UTF_8));
                        } else handle(command,output);
                    } catch (Throwable e) {
                        output.write((new JSONObject().put("error",e.toString()).toString()+"\n")
                                .getBytes(StandardCharsets.UTF_8));
                    }
                } catch (Exception interrupted) {
                    if (closed) break;
                } finally {
                    if (!retained) try { connection.close(); } catch(Exception ignored) { }
                }
            }
        } catch (Exception e) {
            stopSelf();
        }
    }

    private void handle(String command,OutputStream output) throws Exception {
        JSONObject info=new JSONObject();
        Bitmap still=null;
        boolean sendMovie=false;
        if (command.equals("start")) attach(true);
        if (command.equals("photo")) attach(false);
        if (command.equals("beat") && active) beat=SystemClock.elapsedRealtime();
        if (command.equals("probe-frame")) {
            // Static task after consent. Ask Android for a fresh buffer,
            // never reuse the old bitmap or start a second projection.
            synchronized (mutex) {
                if (owner!=null && !closed && active && initialized && visible && reader!=null &&
                        encoder!=null && encoder.frames==1 && encoder.error.isEmpty() && problem.isEmpty()) {
                    ImageReader current=reader;
                    window.setSurface(null);
                    // Give SurfaceFlinger a vsync to detach before requesting a fresh buffer.
                    handler.postDelayed(()->{
                        synchronized (mutex) {
                            if (!closed && active && visible && current==reader && owner!=null)
                                window.setSurface(current.getSurface());
                        }
                    },120);
                    beat=SystemClock.elapsedRealtime();
                }
            }
        }
        if (command.equals("refresh")) {
            synchronized (mutex) {
                if (owner!=null && !closed && active && initialized && visible && reader!=null &&
                    bitmap==null && lastFrame==0 && problem.isEmpty() &&
                    (encoder==null || encoder.frames==0)) {
                    window.setSurface(null);
                    window.setSurface(reader.getSurface());
                    beat=SystemClock.elapsedRealtime();
                }
            }
        }
        if (command.equals("image")) {
            synchronized(mutex) {
                if (!active || !visible || bitmap==null) throw new IllegalStateException("no target pixels");
                still=bitmap;
                info.put("pixels",still.getWidth()*still.getHeight()).put("elapsed",lastFrame);
            }
        }
        if (command.equals("stop")) {
            detach("completed");
            Encoder last=encoder;
            if (last!=null) {
                try { last.finish(info); }
                finally { encoder=null; }
                sendMovie=true;
            }
        }
        if (command.equals("close")) detach("owner ended");
        info.put("target",target).put("active",active).put("visible",visible).put("initialized",initialized)
            .put("width",width).put("height",height).put("ready",active && bitmap!=null &&
                (encoder==null || encoder.frames>0)).put("elapsedNow",SystemClock.elapsedRealtime())
            .put("lastFrame",lastFrame).put("reason",reason).put("problem",problem);
        if (encoder!=null) info.put("encoded",encoder.frames).put("codec",encoder.error);
        output.write((info.toString()+"\n").getBytes(StandardCharsets.UTF_8));
        if (still!=null) still.compress(Bitmap.CompressFormat.PNG,100,output);
        if (sendMovie) {
            try (FileInputStream input=new FileInputStream(movie)) {
                byte[] buffer=new byte[65536];
                int count;
                while ((count=input.read(buffer))>0) output.write(buffer,0,count);
            }
        }
        output.flush();
        if (command.equals("close")) stopSelf();
    }

    @Override public void onDestroy() {
        closed=true;
        detach("projection ended");
        try { if (owner!=null) owner.close(); } catch(Exception ignored) { }
        try { if (listener!=null) listener.close(); } catch(Exception ignored) { }
        if (window!=null) window.release();
        if (projection!=null) projection.stop();
        if (worker!=null) worker.quitSafely();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
