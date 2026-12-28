package main

import "testing"

func FuzzHello(f *testing.F) {
	f.Add([]byte("{\"role\":\"phone\",\"room\":\"AAAAAAAAAAAAAAAAAAAAAA\",\"tok\":\"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\"}\n"))
	f.Add([]byte("{\"role\":1,\"role\":2}\n"))
	f.Fuzz(func(t *testing.T, b []byte) {
		if h, ok := parseHello(b); ok && (len(b) > 512 || len(h.Room) != 22 || len(h.Token) != 43 || (h.Role == "data") != (len(h.CID) == 22)) {
			t.Fatal("invalid hello")
		}
	})
}
func FuzzControl(f *testing.F) {
	f.Add([]byte("{\"ping\":1}\n"))
	f.Add([]byte("{\"allow\":[\"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\"]}\n"))
	f.Fuzz(func(t *testing.T, b []byte) {
		if m, ok := parseControl(b); ok {
			if len(b) > 4096 || len(m) > 32 {
				t.Fatal("invalid control")
			}
			for k := range m {
				if len(k) != 43 {
					t.Fatal("invalid hash")
				}
			}
		}
	})
}
