package main

import (
	"bufio"
	"crypto/rand"
	"embed"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	webview "github.com/webview/webview_go"
)

//go:embed web
var webFiles embed.FS

var version = "dev"

const (
	appTitle       = "NeuTTS 本地语音"
	engineReadyPfx = "NEUTTS_ENGINE_READY "
)

func main() {
	log.SetFlags(0)
	log.SetPrefix("[neutts] ")

	selftestUI := flag.Bool("selftest-ui", false, "只验证原生窗口与内嵌页面（不需要引擎和模型）")
	selftest := flag.Bool("selftest", false, "端到端自检：启动引擎、合成一句话并校验 WAV")
	debug := flag.Bool("debug", false, "打开 WebKit 开发者工具")
	flag.Parse()

	mode := ""
	if *selftest {
		mode = "full"
	} else if *selftestUI {
		mode = "ui"
	}

	baseDir, err := bundleDir()
	if err != nil {
		log.Fatalf("定位程序目录失败: %v", err)
	}

	token, err := randomToken()
	if err != nil {
		log.Fatalf("生成访问令牌失败: %v", err)
	}

	enginePort := 0
	if mode != "ui" {
		port, cmd, err := startEngine(baseDir, token)
		if err != nil {
			log.Fatalf("启动语音引擎失败: %v", err)
		}
		enginePort = port
		defer stopEngine(cmd)
	}

	mux := http.NewServeMux()
	if enginePort > 0 {
		target := &url.URL{Scheme: "http", Host: fmt.Sprintf("127.0.0.1:%d", enginePort)}
		mux.Handle("/api/", newProxy(target, token))
	} else {
		mux.HandleFunc("/api/", func(w http.ResponseWriter, r *http.Request) {
			writeJSONError(w, http.StatusServiceUnavailable, "engine not running")
		})
	}
	staticFS, err := fs.Sub(webFiles, "web")
	if err != nil {
		log.Fatalf("读取内嵌页面失败: %v", err)
	}
	mux.Handle("/", http.FileServer(http.FS(staticFS)))

	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		log.Fatalf("监听本地端口失败: %v", err)
	}
	server := &http.Server{Handler: mux}
	go func() { _ = server.Serve(ln) }()
	defer server.Close()

	pageURL := "http://" + ln.Addr().String() + "/"
	fmt.Printf("%s %s（界面 %s）\n", appTitle, version, pageURL)

	w := webview.New(*debug)
	defer w.Destroy()
	w.SetTitle(appTitle)
	w.SetSize(980, 800, webview.HintNone)

	if err := w.Bind("neuttsSaveWav", saveWav); err != nil {
		log.Fatalf("绑定保存回调失败: %v", err)
	}

	var (
		reportMu sync.Mutex
		report   string
		got      bool
	)

	if mode != "" {
		if err := w.Bind("neuttsReport", func(payload string) {
			reportMu.Lock()
			report = payload
			got = true
			reportMu.Unlock()
			w.Terminate()
		}); err != nil {
			log.Fatalf("绑定自检回调失败: %v", err)
		}
		w.Init(fmt.Sprintf("window.__NEUTTS_SELFTEST=%q;", mode))
		go func() {
			time.Sleep(240 * time.Second)
			fmt.Println("SELFTEST_FAIL timeout waiting for page report")
			os.Exit(1)
		}()
	}

	w.Navigate(pageURL)
	w.Run()

	if mode != "" {
		reportMu.Lock()
		payload, ok := report, got
		reportMu.Unlock()
		if !ok {
			fmt.Println("SELFTEST_FAIL window closed before reporting")
			os.Exit(1)
		}
		var res struct {
			OK    bool   `json:"ok"`
			Error string `json:"error"`
		}
		if err := json.Unmarshal([]byte(payload), &res); err != nil || !res.OK {
			fmt.Printf("SELFTEST_FAIL %s\n", payload)
			os.Exit(1)
		}
		fmt.Printf("SELFTEST_OK %s\n", payload)
	}
}

func bundleDir() (string, error) {
	exe, err := os.Executable()
	if err != nil {
		return "", err
	}
	resolved, err := filepath.EvalSymlinks(exe)
	if err != nil {
		resolved = exe
	}
	return filepath.Dir(resolved), nil
}

func randomToken() (string, error) {
	buf := make([]byte, 16)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	return hex.EncodeToString(buf), nil
}

func startEngine(baseDir, token string) (int, *exec.Cmd, error) {
	python := filepath.Join(baseDir, "runtime", "python", "bin", "python3")
	script := filepath.Join(baseDir, "engine", "server.py")
	models := filepath.Join(baseDir, "models")
	if envModels := os.Getenv("NEUTTS_MODELS_DIR"); envModels != "" {
		models = envModels
	}
	for _, p := range []string{python, script, models} {
		if _, err := os.Stat(p); err != nil {
			return 0, nil, fmt.Errorf("缺少打包文件 %s（请在完整发布包内运行）: %w", p, err)
		}
	}

	cmd := exec.Command(python, "-u", script, "--port", "0", "--models", models)
	cmd.Dir = baseDir
	env := os.Environ()
	env = append(env,
		"NEUTTS_TOKEN="+token,
		"NEUTTS_TELEMETRY=0",
		"DO_NOT_TRACK=1",
		"PYTHONPATH="+filepath.Join(baseDir, "runtime", "pylibs"),
		"PYTHONDONTWRITEBYTECODE=1",
		"PYTHONUTF8=1",
		"PYTHONNOUSERSITE=1",
	)
	cmd.Env = env

	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return 0, nil, err
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		return 0, nil, err
	}
	if err := cmd.Start(); err != nil {
		return 0, nil, fmt.Errorf("无法启动 %s: %w", python, err)
	}

	ready := make(chan int, 1)
	failed := make(chan error, 1)

	go func() {
		sc := bufio.NewScanner(stdout)
		sc.Buffer(make([]byte, 0, 64*1024), 1024*1024)
		sent := false
		for sc.Scan() {
			line := sc.Text()
			if strings.HasPrefix(line, engineReadyPfx) {
				var info struct {
					Port int `json:"port"`
				}
				if err := json.Unmarshal([]byte(strings.TrimPrefix(line, engineReadyPfx)), &info); err != nil || info.Port <= 0 {
					failed <- fmt.Errorf("引擎就绪消息无效: %q", line)
					return
				}
				if !sent {
					sent = true
					ready <- info.Port
				}
				continue
			}
			if strings.TrimSpace(line) != "" {
				fmt.Println("[engine] " + line)
			}
		}
		if !sent {
			failed <- errors.New("语音引擎在就绪前退出")
		}
	}()
	go func() {
		sc := bufio.NewScanner(stderr)
		sc.Buffer(make([]byte, 0, 64*1024), 1024*1024)
		for sc.Scan() {
			fmt.Fprintln(os.Stderr, "[engine] "+sc.Text())
		}
	}()

	select {
	case port := <-ready:
		return port, cmd, nil
	case err := <-failed:
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
		return 0, nil, err
	case <-time.After(120 * time.Second):
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
		return 0, nil, errors.New("等待语音引擎就绪超时（120 秒）")
	}
}

func stopEngine(cmd *exec.Cmd) {
	if cmd == nil || cmd.Process == nil {
		return
	}
	_ = cmd.Process.Signal(syscall.SIGTERM)
	done := make(chan struct{})
	go func() {
		_ = cmd.Wait()
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(3 * time.Second):
		_ = cmd.Process.Kill()
		<-done
	}
}

func newProxy(target *url.URL, token string) http.Handler {
	proxy := httputil.NewSingleHostReverseProxy(target)
	proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		writeJSONError(w, http.StatusBadGateway, "语音引擎不可用: "+err.Error())
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set("X-Neutts-Token", token)
		proxy.ServeHTTP(w, r)
	})
}

// saveWav writes the synthesized WAV into the user's download folder and
// returns the absolute path. WebKitGTK's webview shell has no download
// handler, so the page calls this binding instead of a download link.
func saveWav(name, encoded string) (string, error) {
	data, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return "", fmt.Errorf("音频数据解码失败: %w", err)
	}
	if len(data) < 44 || string(data[:4]) != "RIFF" {
		return "", errors.New("音频数据无效")
	}
	dir := downloadDir()
	name = filepath.Base(strings.TrimSpace(name))
	if name == "" || name == "." || name == string(filepath.Separator) {
		name = "neutts.wav"
	}
	if !strings.HasSuffix(strings.ToLower(name), ".wav") {
		name += ".wav"
	}
	path := filepath.Join(dir, name)
	for i := 1; ; i++ {
		if _, err := os.Stat(path); os.IsNotExist(err) {
			break
		}
		ext := filepath.Ext(name)
		path = filepath.Join(dir, fmt.Sprintf("%s-%d%s", strings.TrimSuffix(name, ext), i, ext))
	}
	if err := os.WriteFile(path, data, 0o644); err != nil {
		return "", fmt.Errorf("写入文件失败: %w", err)
	}
	return path, nil
}

func downloadDir() string {
	if out, err := exec.Command("xdg-user-dir", "DOWNLOAD").Output(); err == nil {
		p := strings.TrimSpace(string(out))
		if p != "" && p != os.Getenv("HOME") {
			if st, err := os.Stat(p); err == nil && st.IsDir() {
				return p
			}
		}
	}
	if home, err := os.UserHomeDir(); err == nil {
		downloads := filepath.Join(home, "Downloads")
		if st, err := os.Stat(downloads); err == nil && st.IsDir() {
			return downloads
		}
		return home
	}
	return os.TempDir()
}

func writeJSONError(w http.ResponseWriter, status int, msg string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{"error": msg})
}
