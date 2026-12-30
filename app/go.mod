module neutts-app

go 1.22

require github.com/webview/webview_go v0.0.0-20240831120633-6173450d4dd6

// 本地 vendored 副本：仅把 cgo 的 pkg-config 从 webkit2gtk-4.0 改为 webkit2gtk-4.1
replace github.com/webview/webview_go => ./third_party/webview_go
