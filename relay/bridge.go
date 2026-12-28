package main

import (
	"io"
	"sync"
	"time"
)

// 每次只放行一个小块，空闲时间不累积额度。两个方向共用同一份预算。
type pacer struct {
	rate int64
	mu   sync.Mutex
	next time.Time
}

func (p *pacer) wait(n int, stop <-chan struct{}) bool {
	if p.rate == 0 {
		return true
	}
	p.mu.Lock()
	now := time.Now()
	if p.next.Before(now) {
		p.next = now
	}
	p.next = p.next.Add(time.Duration(int64(n) * int64(time.Second) / p.rate))
	delay := p.next.Sub(now)
	p.mu.Unlock()
	t := time.NewTimer(delay)
	defer t.Stop()
	select {
	case <-t.C:
		return true
	case <-stop:
		return false
	}
}

type result struct {
	n  int64
	ok bool
}

func (s *server) bridge(a, b *peer, offline, revoked <-chan struct{}) int64 {
	local := pacer{rate: s.cfg.Rate}
	size := 16384
	for _, rate := range []int64{local.rate, s.total.rate} {
		if rate > 0 && rate < int64(size)*20 {
			size = max(1, int(rate/20))
		}
	}
	stop := make(chan struct{})
	done := make(chan result, 2)
	pump := func(dst, src *peer) {
		var r result
		defer func() {
			if recover() != nil {
				r.ok = false
			}
			done <- r
		}()
		buf := make([]byte, size)
		for {
			n, e := src.Read(buf)
			if n > 0 {
				if !local.wait(n, stop) || !s.total.wait(n, stop) {
					return
				}
				sent, err := dst.Write(buf[:n])
				r.n += int64(sent)
				if err != nil {
					return
				}
			}
			if e != nil {
				r.ok = e == io.EOF
				return
			}
		}
	}
	go pump(a, b)
	go pump(b, a)
	var total int64
	left := 2
	for left > 0 {
		select {
		case r := <-done:
			total += r.n
			left--
			if r.ok && left != 0 {
				// 只中止另一方向的读，让已读出的块写完。
				a.SetReadDeadline(time.Now())
				b.SetReadDeadline(time.Now())
				a.SetWriteDeadline(time.Now().Add(3 * time.Second))
				b.SetWriteDeadline(time.Now().Add(3 * time.Second))
				continue
			}
		case <-offline:
		case <-revoked:
		case <-s.halt:
		}
		close(stop)
		a.NetConn().Close()
		b.NetConn().Close()
		for ; left > 0; left-- {
			total += (<-done).n
		}
	}
	return total
}
