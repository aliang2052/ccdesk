package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"io"
)

// 摘要取随机字节，编码只用于传输。
func hashBytes(b []byte) string {
	h := sha256.Sum256(b)
	return b64.EncodeToString(h[:])
}

type hello struct{ Role, Room, Token, CID string }

// 仅接受一层对象，拒绝重复键、大小写别名和尾随数据。
func fields(line []byte, limit int) map[string]json.RawMessage {
	if len(line) > limit || len(line) == 0 || line[len(line)-1] != '\n' {
		return nil
	}
	d := json.NewDecoder(bytes.NewReader(line))
	if tok, e := d.Token(); e != nil || tok != json.Delim('{') {
		return nil
	}
	m := make(map[string]json.RawMessage)
	for d.More() {
		k, e := d.Token()
		key, ok := k.(string)
		var val json.RawMessage
		if e != nil || !ok || len(m) >= 4 || m[key] != nil || d.Decode(&val) != nil {
			return nil
		}
		m[key] = val
	}
	if tok, e := d.Token(); e != nil || tok != json.Delim('}') || d.Decode(new(any)) != io.EOF {
		return nil
	}
	return m
}

func parseHello(line []byte) (h hello, ok bool) {
	m := fields(line, 512)
	if json.Unmarshal(m["role"], &h.Role) != nil || json.Unmarshal(m["room"], &h.Room) != nil || json.Unmarshal(m["tok"], &h.Token) != nil || decode(h.Room, 16) == nil || decode(h.Token, 32) == nil {
		return
	}
	switch h.Role {
	case "phone", "host":
		ok = len(m) == 3
	case "data":
		ok = len(m) == 4 && json.Unmarshal(m["cid"], &h.CID) == nil && decode(h.CID, 16) != nil
	}
	return
}

func parseControl(line []byte) (map[string]bool, bool) {
	m := fields(line, 4096)
	if len(m) != 1 {
		return nil, false
	}
	if len(line) <= 512 && string(m["ping"]) == "1" {
		return nil, true
	}
	var list []string
	if json.Unmarshal(m["allow"], &list) != nil || list == nil || len(list) > 32 {
		return nil, false
	}
	set := make(map[string]bool, len(list))
	for _, v := range list {
		if decode(v, 32) == nil || set[v] {
			return nil, false
		}
		set[v] = true
	}
	return set, true
}
