package main

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"os"
	"runtime"
	"strings"
	"syscall"
	"testing"
	"time"
)

type fixture struct {
	t                    *testing.T
	addr, room, key, dev string
	s                    *server
}

func start(t *testing.T, configFn func(*config)) *fixture {
	ln, e := net.Listen("tcp", "127.0.0.1:0")
	if e != nil {
		t.Fatal(e)
	}
	path := t.TempDir() + "/config"
	line, e := generate(path, ln.Addr().String())
	if e != nil {
		t.Fatal(e)
	}
	var info map[string]string
	json.Unmarshal([]byte(line), &info)
	c, e := readConfig(path)
	if e != nil {
		t.Fatal(e)
	}
	c.Total = 0
	if configFn != nil {
		configFn(&c)
	}
	done := make(chan struct{})
	s := newServer(c)
	go func() { s.serve(ln); close(done) }()
	t.Cleanup(func() {
		ln.Close()
		select {
		case <-done:
		case <-time.After(6 * time.Second):
			t.Error("shutdown blocked")
		}
	})
	return &fixture{t, c.Listen, c.Room, info["t"], random(32), s}
}

type client struct {
	*tls.Conn
	r *bufio.Reader
	t *testing.T
}

func (f *fixture) dial() *client {
	c, e := tls.Dial("tcp", f.addr, &tls.Config{InsecureSkipVerify: true, MinVersion: tls.VersionTLS13})
	if e != nil {
		f.t.Fatal(e)
	}
	f.t.Cleanup(func() { c.Close() })
	c.SetDeadline(time.Now().Add(45 * time.Second))
	return &client{c, bufio.NewReader(c), f.t}
}
func (c *client) line() map[string]any {
	line, err := c.r.ReadBytes('\n')
	var v map[string]any
	if err != nil || json.Unmarshal(line, &v) != nil {
		c.t.Fatalf("line %q: %v", line, err)
	}
	return v
}
func (c *client) want(reason string) {
	c.t.Helper()
	m := c.line()
	if reason == "" && m["ok"] == true || reason != "" && m["err"] == reason {
		return
	}
	c.t.Fatalf("want %q, got %v", reason, m)
}
func (c *client) closed() {
	c.SetReadDeadline(time.Now().Add(2 * time.Second))
	if _, e := c.r.ReadByte(); e != io.EOF && !errors.Is(e, syscall.ECONNRESET) {
		c.t.Fatalf("not closed: %v", e)
	}
}
func (f *fixture) hello(role, id string) []byte {
	tok := f.key
	if role == "phone" {
		tok = f.dev
	}
	h := map[string]string{"role": role, "room": f.room, "tok": tok}
	if id != "" {
		h["cid"] = id
	}
	b, _ := json.Marshal(h)
	return append(b, '\n')
}
func (f *fixture) login(role, id string) (*client, []byte) {
	c := f.dial()
	b := f.hello(role, id)
	c.Write(b)
	return c, b
}
func (f *fixture) host() *client {
	h, _ := f.login("host", "")
	h.want("")
	hash := hashBytes(decode(f.dev, 32))
	fmt.Fprintf(h, "{\"allow\":[%q]}\n", hash)
	deadline := time.Now().Add(time.Second)
	for {
		f.s.mu.Lock()
		ok := f.s.allow[hash]
		f.s.mu.Unlock()
		if ok {
			return h
		}
		if time.Now().After(deadline) {
			f.t.Fatal("allow not applied")
		}
		time.Sleep(time.Millisecond)
	}
}
func (f *fixture) pair(h *client) (*client, *client) {
	a, _ := f.login("phone", "")
	id := h.line()["open"].(string)
	b, _ := f.login("data", id)
	a.want("")
	b.want("")
	return a, b
}

func TestAuth(t *testing.T) {
	f := start(t, nil)
	var logs bytes.Buffer
	out := log.Writer()
	log.SetOutput(&logs)
	defer log.SetOutput(out)
	h := f.host()
	a, _ := f.login("phone", "")
	id := h.line()["open"].(string)
	d, _ := f.login("data", id)
	a.want("")
	d.want("")
	wrong := func(role, room, token string) []byte {
		return []byte(fmt.Sprintf("{\"role\":%q,\"room\":%q,\"tok\":%q}\n", role, room, token))
	}
	for i, line := range [][]byte{
		wrong("host", f.room, random(32)), []byte("{\"role\":\"phone\"}\n"), wrong("host", f.room, f.dev), wrong("phone", random(16), f.dev),
		f.hello("data", random(16)), f.hello("data", id), wrong("phone", f.room, random(32)), wrong("phone", f.room, f.key),
		[]byte(strings.Repeat("x", 513) + "\n"), []byte(strings.Repeat("[", 240) + strings.Repeat("]", 240) + "\n"),
		[]byte("{\"role\":\"host\"," + string(f.hello("host", "")[1:])),
	} {
		c := f.dial()
		then := time.Now()
		c.Write(line)
		c.closed()
		dt := time.Since(then)
		if dt < 480*time.Millisecond || dt > 1900*time.Millisecond {
			t.Fatal("distinguishable", i, dt)
		}
		t.Logf("reject %d: empty, %v", i, dt.Round(time.Millisecond))
	}
	for _, secret := range []string{f.key, f.dev, f.room} {
		if strings.Contains(logs.String(), secret) {
			t.Fatal("secret in log")
		}
	}
}
func TestWeakTLSAndPlain(t *testing.T) {
	f := start(t, nil)
	c, e := tls.Dial("tcp", f.addr, &tls.Config{InsecureSkipVerify: true, MaxVersion: tls.VersionTLS12})
	if e == nil {
		c.Close()
		t.Fatal("TLS1.2 accepted")
	}
	raw, e := net.Dial("tcp", f.addr)
	if e != nil {
		t.Fatal(e)
	}
	defer raw.Close()
	raw.SetDeadline(time.Now().Add(3 * time.Second))
	io.WriteString(raw, "GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
	b, e := io.ReadAll(raw)
	if len(b) != 0 || os.IsTimeout(e) {
		t.Fatal("plaintext reply")
	}
}
func TestRevokeAndPipeline(t *testing.T) {
	f := start(t, nil)
	h := f.host()
	a := f.dial()
	a.Write(append(f.hello("phone", ""), "early"...))
	msg := h.line()
	if msg["ip"] != "127.0.0.1" {
		t.Fatal("ip")
	}
	d := f.dial()
	d.Write(append(f.hello("data", msg["open"].(string)), "first"...))
	a.want("")
	d.want("")
	for c, want := range map[*client]string{a: "first", d: "early"} {
		b := make([]byte, 5)
		if _, e := io.ReadFull(c.r, b); e != nil || string(b) != want {
			t.Fatal("lost data")
		}
	}
	go func() {
		for {
			if _, e := a.Write(make([]byte, 4096)); e != nil {
				return
			}
		}
	}()
	if _, e := d.r.ReadByte(); e != nil {
		t.Fatal(e)
	}
	then := time.Now()
	io.WriteString(h, "{\"allow\":[]}\n")
	a.closed()
	d.SetReadDeadline(time.Now().Add(time.Second))
	_, e := io.Copy(io.Discard, d.r)
	if os.IsTimeout(e) || time.Since(then) > time.Second {
		t.Fatal("slow revoke")
	}
	loser, _ := f.login("phone", "")
	loser.closed()
}
func TestHalfOpen(t *testing.T) {
	f := start(t, func(c *config) { c.Unverified = 8 })
	var all []net.Conn
	defer func() {
		for _, c := range all {
			c.Close()
		}
	}()
	for i := 0; i < 3000; i++ {
		c, e := net.DialTimeout("tcp", f.addr, time.Second)
		if e != nil {
			t.Fatal(e)
		}
		all = append(all, c)
	}
	refused := 0
	for _, c := range all[8:] {
		c.SetDeadline(time.Now().Add(10 * time.Millisecond))
		if _, e := c.Read(make([]byte, 1)); e != nil && !os.IsTimeout(e) {
			refused++
		}
	}
	f.s.mu.Lock()
	n := len(f.s.clients)
	f.s.mu.Unlock()
	t.Log("half-open", len(all), "rejected", refused, "admitted", n)
	if refused < 2990 || n > 8 {
		t.Fatal("cap")
	}
}
func TestSlowAndBlock(t *testing.T) {
	f := start(t, func(c *config) { c.Seconds = 1; c.Failures = 1 })
	a := f.dial()
	for i := 0; i < 4; i++ {
		a.Write([]byte(" "))
		time.Sleep(220 * time.Millisecond)
	}
	a.closed()
	raw, e := net.Dial("tcp", f.addr)
	if e != nil {
		t.Fatal(e)
	}
	defer raw.Close()
	raw.SetDeadline(time.Now().Add(time.Second))
	if _, e = raw.Read(make([]byte, 1)); e == nil || os.IsTimeout(e) {
		t.Fatal("not blocked")
	}
}
func TestHomeAddressNotBlocked(t *testing.T) {
	f := start(t, func(c *config) { c.Failures = 1; c.Unverified = 8 })
	h := f.host()
	bad := f.dial()
	bad.Write([]byte("x\n"))
	bad.closed()
	f.pair(h) // 同一出口地址刚失败过，电脑和手机照样能连
	f.s.mu.Lock()
	f.s.hostIP = "192.0.2.1" // 换成别的地址就照封
	f.s.mu.Unlock()
	raw, e := net.Dial("tcp", f.addr)
	if e != nil {
		t.Fatal(e)
	}
	defer raw.Close()
	raw.SetDeadline(time.Now().Add(time.Second))
	if _, e = raw.Read(make([]byte, 1)); e == nil || os.IsTimeout(e) {
		t.Fatal("not blocked")
	}
	// 一个地址最多占四分之一的未验证名额，用完要还
	s := newServer(config{MaxConn: 99, PerIP: 99, Unverified: 8})
	n := 0
	for s.admit(new(net.TCPConn), "198.51.100.7") == "" {
		n++
	}
	if n != 2 || s.admit(new(net.TCPConn), "198.51.100.8") != "" {
		t.Fatal("per-ip waiting", n)
	}
	s.settle("198.51.100.7")
	if s.admit(new(net.TCPConn), "198.51.100.7") != "" {
		t.Fatal("not returned")
	}
}
func TestLimits(t *testing.T) {
	for _, name := range []string{"max", "ip", "unauth"} {
		t.Run(name, func(t *testing.T) {
			f := start(t, func(c *config) {
				switch name {
				case "max":
					c.MaxConn = 1
				case "ip":
					c.PerIP = 1
				case "unauth":
					c.Unverified = 1
				}
			})
			f.dial()
			if c, e := tls.Dial("tcp", f.addr, &tls.Config{InsecureSkipVerify: true}); e == nil {
				c.Close()
				t.Fatal("cap")
			}
		})
	}
}
func TestTakeover(t *testing.T) {
	f := start(t, func(c *config) { c.PerRoom = 1 })
	h := f.host()
	p, d := f.pair(h)
	extra, _ := f.login("phone", "")
	extra.want("busy")
	next := f.host()
	h.closed()
	p.closed()
	d.closed()
	pending, _ := f.login("phone", "")
	id := next.line()["open"].(string)
	next.Close()
	pending.want("offline")
	late, _ := f.login("data", id)
	late.closed()
	off, _ := f.login("phone", "")
	off.want("offline")
}
func TestWaitTimeout(t *testing.T) {
	f := start(t, nil)
	h := f.host()
	a, _ := f.login("phone", "")
	h.line()
	a.want("busy")
}
func TestDuplex(t *testing.T) {
	f := start(t, nil)
	a, b := f.pair(f.host())
	x := bytes.Repeat([]byte("abcdefghij"), 1<<20)
	y := bytes.Repeat([]byte("8765432109"), 1<<20)
	send := func(c *client, data []byte) { c.Write(data) }
	go send(a, x)
	go send(b, y)
	for c, want := range map[*client][]byte{a: y, b: x} {
		got := make([]byte, len(want))
		_, e := io.ReadFull(c.r, got)
		if e != nil || sha256.Sum256(got) != sha256.Sum256(want) {
			t.Fatalf("hash mismatch: %d %v", len(got), e)
		}
		t.Logf("%d bytes sha256=%x", len(got), sha256.Sum256(got))
	}
}
func TestRateAndHalfClose(t *testing.T) {
	for _, global := range []bool{true, false} {
		f := start(t, func(c *config) {
			if global {
				c.Total = 20000
			} else {
				c.Rate = 20000
			}
		})
		a, b := f.pair(f.host())
		then := time.Now()
		a.Write(make([]byte, 6000))
		a.CloseWrite()
		got, e := io.ReadAll(b.r)
		if e != nil || len(got) != 6000 || time.Since(then) < 290*time.Millisecond {
			t.Fatal("rate or FIN")
		}

	}
}
func TestConcurrentAndCleanup(t *testing.T) {
	before := runtime.NumGoroutine()
	f := start(t, func(c *config) { c.PerIP = 600; c.PerRoom = 250 })
	h := f.host()
	var pairs [][2]*client
	for i := 0; i < 240; i++ {
		a, b := f.pair(h)
		pairs = append(pairs, [2]*client{a, b})
	}
	peak := runtime.NumGoroutine()
	for i, p := range pairs {
		p[0].Write([]byte{byte(i)})
		p[0].CloseWrite()
	}
	for i, p := range pairs {
		v, e := p[1].r.ReadByte()
		if e != nil || v != byte(i) {
			t.Fatal("crossed")
		}
		p[1].CloseWrite()
		p[0].closed()
		p[0].Close()
		p[1].Close()
	}
	h.Close()
	end := time.Now().Add(3 * time.Second)
	for runtime.NumGoroutine() > before+1 && time.Now().Before(end) {
		time.Sleep(20 * time.Millisecond)
	}
	after := runtime.NumGoroutine()
	t.Logf("240 pairs, goroutines %d -> %d -> %d (listener running)", before, peak, after)
	if after > before+1 {
		t.Fatal("leak")
	}
}
func TestConfig(t *testing.T) {
	path := t.TempDir() + "/config"
	ln, e := net.Listen("tcp", "127.0.0.1:0")
	if e != nil {
		t.Fatal(e)
	}
	defer ln.Close()
	line, e := generate(path, ln.Addr().String())
	if e != nil {
		t.Fatal(e)
	}
	var info map[string]string
	json.Unmarshal([]byte(line), &info)
	b, _ := os.ReadFile(path)
	if info["t"] == "" || bytes.Contains(b, []byte(info["t"])) {
		t.Fatal("token stored")
	}
	if _, e = generate(path, ln.Addr().String()); e == nil {
		t.Fatal("overwritten")
	}
	check := func() error { return run([]string{"check", "-c", path}) }
	if check() == nil {
		t.Fatal("occupied")
	}
	ln.Close()
	if e = check(); e != nil {
		t.Fatal(e)
	}
	os.Chmod(path, 0640)
	if check() == nil {
		t.Fatal("permissions")
	}
}

func TestBadControl(t *testing.T) {
	f := start(t, nil)
	hashes := make([]string, 33)
	for i := range hashes {
		hashes[i] = random(32)
	}
	huge, _ := json.Marshal(map[string][]string{"allow": hashes})
	for _, line := range []string{string(huge), strings.Repeat("[", 2045) + strings.Repeat("]", 2045), strings.Repeat("x", 4097),
		`{"allow":null}`, `{"ping":true}`, `{"ping":1,"allow":[]}`, `{"allow":["bad"]}`, `{"allow":[],"allow":[]}`} {
		h := f.host()
		io.WriteString(h, line+"\n")
		h.closed()
	}
}

func TestPartialHandshake(t *testing.T) {
	f := start(t, nil)
	raw, e := net.DialTimeout("tcp", f.addr, time.Second)
	if e != nil {
		t.Fatal(e)
	}
	defer raw.Close()
	raw.Write([]byte{22, 3, 1, 0, 80})
	raw.SetReadDeadline(time.Now().Add(7 * time.Second))
	if n, e := raw.Read(make([]byte, 100)); n != 0 || e == nil || os.IsTimeout(e) {
		t.Fatal("handshake limit")
	}
}

func TestMissingHostTokenAndInvalidRole(t *testing.T) {
	f := start(t, nil)
	for _, line := range []string{fmt.Sprintf(`{"role":"host","room":%q}`, f.room), fmt.Sprintf(`{"role":"other","room":%q,"tok":%q}`, f.room, f.key)} {
		c := f.dial()
		io.WriteString(c, line+"\n")
		c.closed()
	}
}
