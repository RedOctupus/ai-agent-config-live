// DevEco API 19. One authenticated owner, one immutable window, no microphone or playback audio.
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <arpa/inet.h>
#include <atomic>
#include <chrono>
#include <cinttypes>
#include <fcntl.h>
#include "hilog/log.h"
#include <poll.h>
#include <random>
#include <string>
#include <thread>
#include <unistd.h>
#include <vector>
#include <zlib.h>
#include "napi/native_api.h"
#include "native_image/native_image.h"
#include "native_image/graphic_error_code.h"
#include "native_buffer/native_buffer.h"
#include "native_window/external_window.h"
#include "multimedia/player_framework/native_avscreen_capture.h"

namespace {
#define TRACE(code) OH_LOG_Print(LOG_APP, LOG_INFO, 0xd037, "MobileScope", "%{public}s=%{public}d", __func__, static_cast<int>(code))
using namespace std::chrono;
constexpr int W = 628, H = 1380;
constexpr int SOURCE_W = 2*W, SOURCE_H = 2*H;
int64_t nowUs() { return duration_cast<microseconds>(steady_clock::now().time_since_epoch()).count(); }

struct Socket {
    int fd;
    explicit Socket(int value) : fd(value) {}
    ~Socket() { if (fd >= 0) close(fd); }
    Socket(const Socket&) = delete;
    bool sendAll(const void* raw, size_t size) const {
        auto cursor = static_cast<const char*>(raw);
        while (size > 0) {
            ssize_t n = send(fd, cursor, size, MSG_NOSIGNAL);
            if (n <= 0) return false;
            cursor += n;
            size -= n;
        }
        return true;
    }
    bool line(const std::string& data) const {
        return sendAll(data.c_str(), data.size()) && sendAll("\n", 1);
    }
    std::string readLine() const {
        std::string cmd;
        char ch;
        while (cmd.size() < 120 && recv(fd, &ch, 1, 0) == 1) {
            if (ch == '\n') return cmd;
            cmd += ch;
        }
        return "";
    }
};

// Consume frames delivered by the OS surface. Sampling the display or taking screenshots
// is deliberately unavailable. A GPU fence must signal before a buffer is read.
struct Source {
    EGLDisplay display = EGL_NO_DISPLAY;
    EGLContext context = EGL_NO_CONTEXT;
    EGLSurface canvas = EGL_NO_SURFACE;
    OH_NativeImage* sink = nullptr;
    OHNativeWindow* output = nullptr;
    OH_AVScreenCapture* capture = nullptr;
    std::atomic<int> state{-1};
    std::atomic<int64_t> frame{0};
    GLuint texture=0, program=0;
    int32_t target;
    explicit Source(int32_t win) : target(win) {}

    static void available(void* arg) { static_cast<Source*>(arg)->frame.store(nowUs()); }
    static void changed(OH_AVScreenCapture*, OH_AVScreenCaptureStateCode value, void* arg) {
        auto self = static_cast<Source*>(arg);
        TRACE(value);
        if (value == OH_SCREEN_CAPTURE_STATE_STARTED) {
            int before = -1;
            self->state.compare_exchange_strong(before, 0);
        } else self->state.store(1);
    }
    static void error(OH_AVScreenCapture*, int32_t, void* arg) { static_cast<Source*>(arg)->state.store(1); }

    bool prepare() {
        if (!eglBindAPI(EGL_OPENGL_ES_API)) return false;
        display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
        EGLConfig config;
        EGLint count = 0;
        const EGLint attrs[] = {EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
            EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
        const EGLint ver[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
        const EGLint shape[] = {EGL_WIDTH, W, EGL_HEIGHT, H, EGL_NONE};
        if (!eglInitialize(display, nullptr, nullptr) ||
            !eglChooseConfig(display, attrs, &config, 1, &count) || count != 1) return false;
        context = eglCreateContext(display, config, EGL_NO_CONTEXT, ver);
        canvas = eglCreatePbufferSurface(display, config, shape);
        if (!eglMakeCurrent(display, canvas, canvas, context)) return false;
        if (!attach()) return false;
        sink = OH_NativeImage_Create(texture, GL_TEXTURE_EXTERNAL_OES);
        if (!sink || OH_NativeImage_SetOnFrameAvailableListener(sink, {this, available})) return false;
        output = OH_NativeImage_AcquireNativeWindow(sink);
        if (!output || OH_NativeWindow_NativeWindowHandleOpt(output, SET_BUFFER_GEOMETRY, SOURCE_W, SOURCE_H) ||
            OH_ConsumerSurface_SetDefaultUsage(sink, NATIVEBUFFER_USAGE_HW_RENDER | NATIVEBUFFER_USAGE_HW_TEXTURE) ||
            OH_ConsumerSurface_SetDefaultSize(sink, SOURCE_W, SOURCE_H)) return false;
        capture = OH_AVScreenCapture_Create();
        OH_AVScreenCaptureConfig cfg{};
        cfg.captureMode = OH_CAPTURE_SPECIFIED_WINDOW;
        cfg.dataType = OH_ORIGINAL_STREAM;
        auto& video = cfg.videoInfo.videoCapInfo;
        video.missionIDs = &target;
        video.missionIDsLen = 1;
        video.videoFrameWidth = SOURCE_W;
        video.videoFrameHeight = SOURCE_H;
        video.videoSource = OH_VIDEO_SOURCE_SURFACE_RGBA;
        return target > 0 && capture && !OH_AVScreenCapture_SetMicrophoneEnabled(capture, false) &&
            !OH_AVScreenCapture_SetStateCallback(capture, changed, this) &&
            !OH_AVScreenCapture_SetErrorCallback(capture, error, this) && !OH_AVScreenCapture_Init(capture, cfg);
    }
    // Leave buffer ownership and recycling with the OS. The emulator retains
    // a full graphics allocation on repeated one-off EGLImage imports.
    bool attach() {
        program = glCreateProgram();
        auto add = [&](GLenum stage, const char* body) {
            auto shader = glCreateShader(stage);
            // This emulator translates external texture shaders in place.
            std::string programBody(body);
            const GLchar* writable=programBody.data();
            glShaderSource(shader, 1, &writable, nullptr);
            glCompileShader(shader);
            glAttachShader(program, shader);
            glDeleteShader(shader);
        };
        add(GL_VERTEX_SHADER,
            "attribute vec2 xy; varying vec2 uv; void main(){"
            "uv=vec2(0.5+xy.x*0.5,0.5-xy.y*0.5); gl_Position=vec4(xy,0.0,1.0);}");
        add(GL_FRAGMENT_SHADER,
            "#extension GL_OES_EGL_image_external : require\n"
            "precision highp float; varying vec2 uv; uniform samplerExternalOES img;"
            "void main(){gl_FragColor=texture2D(img,uv);}");
        glBindAttribLocation(program,0,"xy");
        glLinkProgram(program);
        GLint valid=0;
        glGetProgramiv(program, GL_LINK_STATUS, &valid);
        if (!valid) return false;
        glUseProgram(program);
        static const GLfloat points[]={-1,-1,1,-1,-1,1,1,1};
        glEnableVertexAttribArray(0);
        glVertexAttribPointer(0,2,GL_FLOAT,GL_FALSE,0,points);
        glViewport(0,0,W,H);
        glGenTextures(1,&texture);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES,texture);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_MAG_FILTER,GL_LINEAR);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_MIN_FILTER,GL_LINEAR);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
        glUniform1i(glGetUniformLocation(program,"img"),0);
        return texture && glGetError()==GL_NO_ERROR;
    }

    enum BufferResult { Failed, Discarded, Valid };
    BufferResult acquire(uint8_t* dst) {
        int rc=OH_NativeImage_UpdateSurfaceImage(sink);
        if (rc==NATIVE_ERROR_NO_BUFFER) return Discarded;
        if (rc) { TRACE(rc); return Failed; }
        if (!dst) return Discarded;
        glBindTexture(GL_TEXTURE_EXTERNAL_OES,texture);
        glDrawArrays(GL_TRIANGLE_STRIP,0,4);
        glReadPixels(0,0,W,H,GL_RGBA,GL_UNSIGNED_BYTE,dst);
        auto err=glGetError();
        if (err) { TRACE(err); return Failed; }
        return Valid;
    }
    bool stop() {
        if (!capture) return false;
        auto rc = OH_AVScreenCapture_StopScreenCapture(capture);
        auto close = OH_AVScreenCapture_Release(capture);
        capture = nullptr;
        if (rc || close) { TRACE(rc); TRACE(close); }
        return !rc && !close;
    }
    ~Source() {
        if (capture) stop();
        if (sink) {
            OH_NativeImage_UnsetOnFrameAvailableListener(sink);
            // No more callbacks or pixel reads. Allow the emulator's asynchronous
            // render queue to retire in-flight writes before destroying its surface.
            std::this_thread::sleep_for(milliseconds(400));
        }
        // OH_NativeImage owns the window returned by AcquireNativeWindow.
        if (sink) OH_NativeImage_Destroy(&sink);
        if (texture) glDeleteTextures(1,&texture);
        if (program) glDeleteProgram(program);
        if (display != EGL_NO_DISPLAY) {
            eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
            if (canvas != EGL_NO_SURFACE) eglDestroySurface(display, canvas);
            if (context != EGL_NO_CONTEXT) eglDestroyContext(display, context);
            // The display is shared with the helper's own ArkUI renderer.
        }
    }
};

// Each session owns a live socket. Disconnect, revocation, a transparent surface, or
// loss of heartbeats stops the OS source without requiring another device command.
bool stream(const Socket& owner, int32_t target) {
    Source source(target);
    if (!source.prepare()) return false;
    if (!owner.line("READY " + std::to_string(target) + " " + std::to_string(nowUs()))) return false;
    if (OH_AVScreenCapture_StartScreenCaptureWithSurface(source.capture, source.output)) return false;
    std::vector<uint8_t> rgba(W * H * 4);
    std::vector<uint8_t> compressed(compressBound(rgba.size()));
    int64_t beat = nowUs(), last = 0;
    while (source.state.load() <= 0 && nowUs() - beat < 1800000) {
        pollfd p{owner.fd, POLLIN, 0};
        int rc = poll(&p, 1, 9);
        if (rc < 0 || (p.revents & (POLLERR | POLLHUP | POLLNVAL))) return false;
        if (rc > 0) {
            char ch;
            if (recv(owner.fd, &ch, 1, 0) != 1) return false;
            if (ch == 'q') return source.state.load() == 0 && last > 0 && source.stop();
            if (ch != 'h') return false;
            beat = nowUs();
        }
        auto stamp = source.frame.exchange(0);
        if (!stamp) continue;
        bool read = source.state.load() == 0 && stamp - last >= 65000;
        auto buffer = source.acquire(read ? rgba.data() : nullptr);
        if (buffer == Source::Failed) return false;
        if (!read || buffer != Source::Valid) continue;
        int valid = 0, textured = 0;
        for (int y = 12; y < H; y += 19) for (int x = 11; x < W; x += 17) {
            auto px = rgba.data() + (y * W + x) * 4;
            if (px[3] < 180) continue;
            ++valid;
            int total = px[0] + px[1] + px[2];
            if (total > 24 && total < 742) ++textured;
        }
        if (valid < 300) {
            if (last) { TRACE(valid); return false; }
            continue;
        }
        if (!last && textured < 3) continue;
        uLongf size = compressed.size();
        if (compress2(compressed.data(), &size, rgba.data(), rgba.size(), Z_BEST_SPEED) != Z_OK ||
            source.state.load() != 0 || !owner.line("F " + std::to_string(stamp) + " " + std::to_string(size)) ||
            !owner.sendAll(compressed.data(), size)) return false;
        if (!last) TRACE(1);
        if (nowUs() - stamp > 240000) return false;
        last = stamp;
    }
    TRACE(source.state.load() == 1 ? 201 : 202);
    return false;
}

std::atomic<bool> launched{false};
std::string pairing() {
    std::random_device random;
    std::string value;
    for (int i=0; i<4; ++i) {
        char hex[9];
        snprintf(hex, sizeof(hex), "%08x", static_cast<uint32_t>(random()));
        value += hex;
    }
    return value;
}
void serve(int listener, int32_t target, std::string code) {
    Socket server(listener);
    std::string ticket;
    for (;;) {
        Socket peer(accept(server.fd, nullptr, nullptr));
        if (peer.fd < 0) break;
        timeval ct{1, 0};
        setsockopt(peer.fd, SOL_SOCKET, SO_RCVTIMEO, &ct, sizeof(ct));
        setsockopt(peer.fd, SOL_SOCKET, SO_SNDTIMEO, &ct, sizeof(ct));
        auto cmd = peer.readLine();
        if (ticket.empty()) {
            auto prefix = "PAIR " + code + " ";
            if (cmd.size() == prefix.size() + 48 && cmd.compare(0, prefix.size(), prefix) == 0 &&
                cmd.find_first_not_of("0123456789abcdef", prefix.size()) == std::string::npos) {
                ticket = cmd.substr(prefix.size());
                peer.line("PAIRED " + std::to_string(target));
            }
        } else if (cmd == "OPEN " + ticket) {
            bool complete = stream(peer, target);
            peer.line(std::string(complete ? "END " : "GAP ") + std::to_string(nowUs()));
        } else if (cmd == "CHECK " + ticket) {
            peer.line("IDLE " + std::to_string(target));
        } else if (cmd == "END " + ticket) {
            peer.line("CLOSED");
            break;
        }
    }
    launched.store(false);
}
napi_value start(napi_env env, napi_callback_info info) {
    size_t count=2;
    napi_value args[2], result;
    int32_t target=0, port=0;
    napi_get_cb_info(env, info, &count, args, nullptr, nullptr);
    napi_create_string_utf8(env, "", NAPI_AUTO_LENGTH, &result);
    if (count!=2 || napi_get_value_int32(env,args[0],&target)!=napi_ok ||
        napi_get_value_int32(env,args[1],&port)!=napi_ok ||
        target<=0 || port<1025 || port>65535 || launched.exchange(true)) return result;
    sockaddr_in address{};
    address.sin_family=AF_INET;
    address.sin_port=htons(static_cast<uint16_t>(port));
    address.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    int fd=socket(AF_INET,SOCK_STREAM,0);
    if (fd<0 || bind(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) || listen(fd, 2)) {
        if (fd>=0) close(fd);
        launched.store(false);
        return result;
    }
    auto code=pairing();
    std::thread(serve,fd,target,code).detach();
    napi_create_string_utf8(env,code.c_str(),code.size(),&result);
    return result;
}
napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor entry{"start",nullptr,start,nullptr,nullptr,nullptr,napi_default,nullptr};
    napi_define_properties(env,exports,1,&entry);
    return exports;
}
napi_module app={1,0,nullptr,Init,"scope",nullptr,{nullptr}};
}
extern "C" __attribute__((constructor)) void RegisterScope() { napi_module_register(&app); }
