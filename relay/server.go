package main

import (
	"bufio"
	"crypto/hmac"
	"crypto/tls"
	"errors"
	"fmt"
	"log"
	"math/rand/v2"
	"net"
	"sync"
	"time"
)

type failure struct {
	first, blocked time.Time
	count          int
}

type server struct {
	cfg       config
	allow     map[string]bool
	current   *host
	mu        sync.Mutex
	clients   map[*net.TCPConn]bool
	ips       map[string]int
	bad       map[string]failure
	pending   int
	waiting   map[string]int
	hostIP    string
	halt      chan struct{}
	wg        sync.WaitGroup
	total     pacer
	events    map[string]int
	nextLog   time.Time
	nextSweep time.Time
}

func newServer(c config) *server {
	return &server{
		cfg: c, halt: make(chan struct{}), clients: make(map[*net.TCPConn]bool),
		ips: make(map[string]int), waiting: make(map[string]int), bad: make(map[string]failure),
		events: make(map[string]int), total: pacer{rate: c.Total},
	}
}

// 每分钟每类只记一条明细，其余合并。
func (s *server) event(kind, room, ip string, n int64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := time.Now()
	if !now.Before(s.nextLog) {
		for k, v := range s.events {
			if v > 1 {
				log.Printf("%s repeated=%d", k, v-1)
			}
		}
		clear(s.events)
		s.nextLog = now.Add(time.Minute)
	}
	s.events[kind]++
	if s.events[kind] == 1 {
		if ip != "" {
			log.Printf("%s ip=%s", kind, ip)
		} else {
			log.Printf("%s room=%.6s bytes=%d", kind, room, n)
		}
	}
}

func (s *server) failed(ip string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := time.Now()
	f, known := s.bad[ip]
	if !known && len(s.bad) >= 8192 {
		return
	}
	if now.Sub(f.first) >= time.Minute {
		f = failure{first: now}
	}
	f.count++
	if f.count >= s.cfg.Failures {
		f.blocked = now.Add(time.Minute)
	}
	s.bad[ip] = f
}

func (s *server) admit(c *net.TCPConn, ip string) string {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := time.Now()
	f, known := s.bad[ip]
	// 电脑和旧手机可能共用家里的出口地址，旧手机反复重试时不能连电脑一起封。
	home := ip == s.hostIP
	if !home && now.Before(f.blocked) {
		return "blocked"
	}
	// 限制失败来源表，防止不同来源持续占用内存。
	if !home && !known && len(s.bad) >= 8192 {
		if now.Before(s.nextSweep) {
			return "blocked"
		}
		s.nextSweep = now.Add(time.Second)
		for k, v := range s.bad {
			if !now.Before(v.blocked) && now.Sub(v.first) >= time.Minute {
				delete(s.bad, k)
			}
		}
		if len(s.bad) >= 8192 {
			return "blocked"
		}
	}
	if len(s.clients) >= s.cfg.MaxConn || s.ips[ip] >= s.cfg.PerIP || s.pending >= s.cfg.Unverified || (!home && s.waiting[ip] >= (s.cfg.Unverified+3)/4) {
		return "busy"
	}
	s.clients[c] = true
	s.ips[ip]++
	s.pending++
	s.waiting[ip]++
	return ""
}

// 调用时须持有锁。
func (s *server) settle(ip string) {
	s.pending--
	s.waiting[ip]--
	if s.waiting[ip] == 0 {
		delete(s.waiting, ip)
	}
}

func (s *server) serve(ln net.Listener) {
	for {
		conn, err := ln.Accept()
		if err != nil {
			if errors.Is(err, net.ErrClosed) {
				break
			}
			time.Sleep(100 * time.Millisecond)
			continue
		}
		c := conn.(*net.TCPConn)
		ip := c.RemoteAddr().(*net.TCPAddr).IP.String()
		if why := s.admit(c, ip); why != "" {
			c.Close()
			s.event(why, "", ip, 0)
			continue
		}
		s.wg.Add(1)
		go s.handle(c, ip)
	}
	// 停止接入，给正在传送的数据留出收尾时间。
	timer := time.AfterFunc(3*time.Second, func() {
		s.mu.Lock()
		defer s.mu.Unlock()
		close(s.halt)
		for c := range s.clients {
			c.Close()
		}
	})
	s.wg.Wait()
	timer.Stop()
}

const okLine = "{\"ok\":true}\n"

type peer struct {
	*tls.Conn
	r *bufio.Reader
}

func (c *peer) Read(b []byte) (int, error) { return c.r.Read(b) }
func (c *peer) writeLine(line string) bool {
	c.SetWriteDeadline(time.Now().Add(5 * time.Second))
	_, err := c.Write([]byte(line))
	c.SetWriteDeadline(time.Time{})
	return err == nil
}

func (s *server) handle(raw *net.TCPConn, ip string) {
	defer s.wg.Done()
	defer func() {
		raw.Close()
		s.mu.Lock()
		if s.clients[raw] {
			s.settle(ip)
		}
		delete(s.clients, raw)
		s.ips[ip]--
		if s.ips[ip] == 0 {
			delete(s.ips, ip)
		}
		s.mu.Unlock()
		if recover() != nil {
			s.event("panic", "", ip, 0)
		}
	}()
	deny := func() {
		s.failed(ip)
		s.event("denied", "", ip, 0)
		select {
		case <-time.After(time.Duration(500+rand.IntN(1001)) * time.Millisecond):
		case <-s.halt:
		}
	}
	deadline := time.Now().Add(time.Duration(s.cfg.Seconds) * time.Second)
	t := tls.Server(raw, s.cfg.tls)
	t.SetDeadline(earlier(deadline, 5*time.Second))
	if t.Handshake() != nil {
		deny()
		return
	}
	t.SetDeadline(earlier(deadline, 3*time.Second))
	c := &peer{t, bufio.NewReaderSize(t, 512)}
	line, e := c.r.ReadSlice('\n')
	req, ok := parseHello(line)
	if e != nil || !ok || req.Room != s.cfg.Room {
		deny()
		return
	}
	token := hashBytes(decode(req.Token, 32))
	s.mu.Lock()
	h := s.current
	var p *pair
	if req.Role == "phone" {
		ok = s.allow[token]
	} else {
		ok = hmac.Equal([]byte(s.cfg.HostHash), []byte(token))
		if ok && req.Role == "data" {
			if h != nil {
				p = h.pairs[req.CID]
			}
			ok = p != nil && !p.claimed
			if ok {
				p.claimed = true
			}
		}
	}
	if ok {
		s.clients[raw] = false
		s.settle(ip)
		if req.Role == "host" {
			s.hostIP = ip
		}
	}
	s.mu.Unlock()
	if !ok {
		deny()
		return
	}
	c.SetDeadline(time.Time{})
	switch req.Role {
	case "host":
		s.control(c)
	case "phone":
		s.phone(c, token, ip)
	case "data":
		select {
		case p.match <- c:
			<-p.done
		case <-p.done:
			deny()
		}
	}
}

func earlier(d time.Time, wait time.Duration) time.Time {
	if x := time.Now().Add(wait); x.Before(d) {
		return x
	}
	return d
}

type host struct {
	conn  *peer
	opens chan string
	done  chan struct{}
	pairs map[string]*pair
}
type pair struct {
	token        string
	claimed      bool
	match        chan *peer
	done, cancel chan struct{}
}

func (s *server) replace(h *host, allow map[string]bool) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.current != h {
		return false
	}
	s.allow = allow
	for _, p := range h.pairs {
		if !allow[p.token] {
			select {
			case <-p.cancel:
			default:
				close(p.cancel)
			}
		}
	}
	return true
}

func (s *server) control(c *peer) {
	h := &host{c, make(chan string, s.cfg.PerRoom), make(chan struct{}), make(map[string]*pair)}
	s.mu.Lock()
	old := s.current
	s.current = h
	// 新控制连接必须重新下发名单。
	s.allow = nil
	s.mu.Unlock()
	defer func() {
		s.mu.Lock()
		if s.current == h {
			s.current = nil
		}
		close(h.done)
		s.mu.Unlock()
	}()
	if old != nil {
		old.conn.NetConn().Close()
	}
	s.event("host", s.cfg.Room, "", 0)
	if !c.writeLine(okLine) {
		return
	}
	readDone := make(chan struct{})
	s.wg.Add(1)
	go func() {
		defer s.wg.Done()
		defer close(readDone)
		defer c.NetConn().Close()
		defer func() {
			if recover() != nil {
				s.event("panic", s.cfg.Room, "", 0)
			}
		}()
		r := bufio.NewReaderSize(c.r, 4096)
		for {
			c.SetReadDeadline(time.Now().Add(3 * pingInterval))
			line, e := r.ReadSlice('\n')
			allow, ok := parseControl(line)
			if e != nil || !ok || (allow != nil && !s.replace(h, allow)) {
				return
			}
		}
	}()
	ticker := time.NewTicker(pingInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			if !c.writeLine("{\"ping\":1}\n") {
				return
			}
		case msg := <-h.opens:
			if !c.writeLine(msg) {
				return
			}
		case <-readDone:
			return
		}
	}
}

func (s *server) phone(c *peer, token, ip string) {
	id := random(16)
	p := &pair{token: token, match: make(chan *peer), done: make(chan struct{}), cancel: make(chan struct{})}
	s.mu.Lock()
	h := s.current
	if !s.allow[token] {
		s.mu.Unlock()
		return
	}
	if h == nil {
		s.mu.Unlock()
		c.writeLine("{\"err\":\"offline\"}\n")
		return
	}
	busy := func() { c.writeLine("{\"err\":\"busy\"}\n") }
	if len(h.pairs) >= s.cfg.PerRoom {
		s.mu.Unlock()
		busy()
		return
	}
	h.pairs[id] = p
	s.mu.Unlock()
	defer func() {
		s.mu.Lock()
		delete(h.pairs, id)
		close(p.done)
		s.mu.Unlock()
	}()
	select {
	case h.opens <- fmt.Sprintf("{\"open\":%q,\"ip\":%q}\n", id, ip):
	default:
		busy()
		return
	}
	timer := time.NewTimer(openTimeout)
	defer timer.Stop()
	select {
	case d := <-p.match:
		if !c.writeLine(okLine) || !d.writeLine(okLine) {
			return
		}
		n := s.bridge(c, d, h.done, p.cancel)
		s.event("closed", s.cfg.Room, "", n)
	case <-p.cancel:
		return
	case <-h.done:
		c.writeLine("{\"err\":\"offline\"}\n")
	case <-timer.C:
		busy()
	}
}
