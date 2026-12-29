package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"log"
	"math/big"
	"net"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"syscall"
	"time"
)

type config struct {
	Listen     string `json:"listen"`
	Cert       string `json:"cert"`
	Key        string `json:"private_key"`
	Room       string `json:"room"`
	HostHash   string `json:"host_hash"`
	tls        *tls.Config
	MaxConn    int   `json:"max_connections"`
	PerIP      int   `json:"per_ip"`
	Failures   int   `json:"failures_per_minute"`
	Unverified int   `json:"unverified"`
	Seconds    int   `json:"handshake_seconds"`
	PerRoom    int   `json:"per_room"`
	Rate       int64 `json:"bytes_per_second"`
	Total      int64 `json:"total_bytes_per_second"`
}

func defaults() config {
	return config{MaxConn: 512, PerIP: 96, Failures: 20, Unverified: 64, Seconds: 8, PerRoom: 32, Total: 8 << 20}
}

var b64 = base64.RawURLEncoding.Strict()

func random(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic("random unavailable")
	}
	return b64.EncodeToString(b)
}

func decode(s string, n int) []byte {
	if len(s) != b64.EncodedLen(n) {
		return nil
	}
	b, e := b64.DecodeString(s)
	if e != nil || len(b) != n {
		return nil
	}
	return b
}

func readConfig(path string) (config, error) {
	c := defaults()
	f, e := os.Open(path)
	if e != nil {
		return c, errors.New("cannot open config")
	}
	defer f.Close()
	st, e := f.Stat()
	if e != nil || !st.Mode().IsRegular() || st.Mode().Perm() & ^os.FileMode(0600) != 0 {
		return c, errors.New("config must be a regular file with mode 0600 or stricter")
	}
	raw, e := io.ReadAll(io.LimitReader(f, 16385))
	invalid := errors.New("invalid config")
	if e != nil || len(raw) > 16384 {
		return c, invalid
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	if d.Decode(&c) != nil || d.Decode(new(any)) != io.EOF || decode(c.HostHash, 32) == nil || decode(c.Room, 16) == nil {
		return c, invalid
	}
	host, p, e := net.SplitHostPort(c.Listen)
	port, err := strconv.Atoi(p)
	if e != nil || (host != "" && net.ParseIP(host) == nil) || err != nil || port < 1 || port > 65535 {
		return c, errors.New("invalid listen address")
	}
	for _, v := range []int{c.MaxConn, c.PerIP, c.Failures, c.Unverified, c.Seconds, c.PerRoom} {
		if v < 1 || v > 65535 {
			return c, invalid
		}
	}
	if c.Seconds > 8 || c.Rate < 0 || c.Total < 0 {
		return c, invalid
	}
	resolve := func(name string) string {
		if filepath.IsAbs(name) {
			return name
		}
		return filepath.Join(filepath.Dir(path), name)
	}
	cert, key := resolve(c.Cert), resolve(c.Key)
	st, e = os.Stat(key)
	if e != nil || !st.Mode().IsRegular() || st.Mode().Perm() & ^os.FileMode(0600) != 0 {
		return c, invalid
	}
	pair, e := tls.LoadX509KeyPair(cert, key)
	if e != nil {
		return c, invalid
	}
	leaf, e := x509.ParseCertificate(pair.Certificate[0])
	if e != nil || time.Now().Before(leaf.NotBefore) || time.Now().After(leaf.NotAfter) {
		return c, invalid
	}
	c.tls = &tls.Config{MinVersion: tls.VersionTLS13, SessionTicketsDisabled: true, Certificates: []tls.Certificate{pair}}
	return c, nil
}

func generate(path, listen string) (string, error) {
	host, p, e := net.SplitHostPort(listen)
	port, err := strconv.Atoi(p)
	if e != nil || err != nil || port < 1 || port > 65535 || (host != "" && net.ParseIP(host) == nil) {
		return "", errors.New("invalid listen address")
	}
	k, e := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if e != nil {
		return "", e
	}
	serial, e := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 128))
	if e != nil {
		return "", e
	}
	now := time.Now()
	t := &x509.Certificate{
		SerialNumber: serial, NotBefore: now.Add(-time.Hour), NotAfter: now.AddDate(30, 0, 0),
		KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	der, e := x509.CreateCertificate(rand.Reader, t, t, &k.PublicKey, k)
	if e != nil {
		return "", e
	}
	key, e := x509.MarshalECPrivateKey(k)
	if e != nil {
		return "", e
	}
	c := defaults()
	token := random(32)
	c.Listen = listen
	c.Key = "relay.key"
	c.Cert = "relay.crt"
	c.Room = random(16)
	c.HostHash = hashBytes(decode(token, 32))
	raw, _ := json.MarshalIndent(c, "", "  ")
	dir := filepath.Dir(path)
	var created []string
	complete := false
	defer func() {
		if !complete {
			for _, name := range created {
				os.Remove(name)
			}
		}
	}()
	for _, item := range []struct {
		name string
		data []byte
	}{
		{filepath.Join(dir, c.Key), pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: key})},
		{filepath.Join(dir, c.Cert), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})},
		{path, append(raw, '\n')},
	} {
		f, e := os.OpenFile(item.name, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if e != nil {
			return "", errors.New("cannot create new relay files")
		}
		created = append(created, item.name)
		_, e = f.Write(item.data)
		if f.Close() != nil || e != nil {
			return "", errors.New("write failed")
		}
	}
	complete = true
	if host == "" || net.ParseIP(host).IsUnspecified() {
		listen = net.JoinHostPort("relay.example.invalid", p)
	}
	line, _ := json.Marshal(map[string]string{"r": listen, "rk": hashBytes(der), "m": c.Room, "t": token})
	return string(line), nil
}

func run(args []string) error {
	if len(args) == 5 && args[0] == "init" && args[1] == "-c" && args[3] == "-listen" {
		line, e := generate(args[2], args[4])
		if e != nil {
			return e
		}
		_, e = fmt.Println(line)
		return e
	}
	check := len(args) > 0 && args[0] == "check"
	if check {
		args = args[1:]
	}
	if len(args) != 2 || args[0] != "-c" {
		return errors.New("usage: relay init -c FILE -listen IP:PORT | relay [check] -c FILE")
	}
	cfg, e := readConfig(args[1])
	if e != nil {
		return e
	}
	ln, e := listen(cfg.Listen, check)
	if e != nil {
		return errors.New("cannot listen: port occupied or unavailable")
	}
	defer ln.Close()
	if check {
		return nil
	}
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	defer signal.Stop(stop)
	s := newServer(cfg)
	go func() { <-stop; ln.Close() }()
	log.Print("start")
	s.serve(ln)
	log.Print("stop")
	return nil
}

// systemd 代为监听时直接用传进来的端口，程序本身可以没有网络。
func listen(addr string, check bool) (net.Listener, error) {
	if !check && os.Getenv("LISTEN_PID") == strconv.Itoa(os.Getpid()) {
		if os.Getenv("LISTEN_FDS") != "1" {
			return nil, errors.New("expected one socket")
		}
		f := os.NewFile(3, "listen")
		defer f.Close()
		return net.FileListener(f)
	}
	return net.Listen("tcp", addr)
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		log.Fatal(err)
	}
}

const (
	pingInterval = 25 * time.Second
	openTimeout  = 10 * time.Second
)
