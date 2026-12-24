package cn.lab.projection;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.MediaMetadataRetriever;
import android.media.MediaMuxer;
import android.os.Handler;
import android.view.Surface;

import org.json.JSONObject;
import java.io.File;
import java.nio.ByteBuffer;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Use actual application frames, and expose readiness only after encoder output. */
final class Encoder {
    private final MediaCodec codec;
    private final Surface surface;
    private final MediaMuxer muxer;
    private final File file;
    private final CountDownLatch ended=new CountDownLatch(1);
    private int track=-1;
    private long first,last;
    volatile int frames;
    volatile String error="";

    Encoder(File output,int width,int height,Handler handler) throws Exception {
        file=output;
        muxer=new MediaMuxer(file.getPath(), MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
        MediaFormat format=MediaFormat.createVideoFormat("video/avc",width,height);
        format.setInteger(MediaFormat.KEY_COLOR_FORMAT,MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        format.setInteger(MediaFormat.KEY_BIT_RATE,2400000);
        format.setInteger(MediaFormat.KEY_FRAME_RATE,30);
        format.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL,1);
        codec=MediaCodec.createEncoderByType("video/avc");
        codec.setCallback(new MediaCodec.Callback(){
            @Override public void onInputBufferAvailable(MediaCodec c,int i) { }
            @Override public void onOutputFormatChanged(MediaCodec c,MediaFormat f) {
                track=muxer.addTrack(f);
                muxer.start();
            }
            @Override public void onError(MediaCodec c,MediaCodec.CodecException e) {
                error=e.toString();
                ended.countDown();
            }
            @Override public void onOutputBufferAvailable(MediaCodec c,int i,MediaCodec.BufferInfo info) {
                try {
                    if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG)==0 && info.size>0 && track>=0) {
                        ByteBuffer data=c.getOutputBuffer(i);
                        muxer.writeSampleData(track,data,info);
                        frames++;
                    }
                } catch (Exception e) {
                    error=e.toString();
                } finally {
                    c.releaseOutputBuffer(i,false);
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM)!=0) ended.countDown();
                }
            }
        },handler);
        codec.configure(format,null,null,MediaCodec.CONFIGURE_FLAG_ENCODE);
        surface=codec.createInputSurface();
        codec.start();
    }

    void draw(Bitmap image,long time) {
        if (last>0 && time-last<32) return;
        if (first==0) first=time;
        Canvas canvas=surface.lockHardwareCanvas();
        try { canvas.drawBitmap(image,0f,0f,null); }
        finally { surface.unlockCanvasAndPost(canvas); }
        last=time;
    }

    void end() {
        try { codec.signalEndOfInputStream(); }
        catch (RuntimeException ex) { error=ex.toString(); ended.countDown(); }
    }

    void finish(JSONObject status) throws Exception {
        boolean done=ended.await(3500,TimeUnit.MILLISECONDS);
        try { codec.stop(); }
        finally { codec.release(); surface.release(); }
        try { if (track!=-1) muxer.stop(); }
        finally { muxer.release(); }
        if (!done || frames==0 || !error.isEmpty()) throw new IllegalStateException("invalid stream "+error);
        try (MediaMetadataRetriever probe=new MediaMetadataRetriever()) {
            probe.setDataSource(file.getPath());
            int duration=Integer.parseInt(probe.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION));
            Bitmap sample=probe.getFrameAtTime(0);
            status.put("duration",duration/1000.0).put("frames",frames).put("first",first).put("last",last)
                .put("audio",probe.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_AUDIO)!=null)
                .put("decoded",sample!=null);
            if (sample!=null) sample.recycle();
        }
    }
}
