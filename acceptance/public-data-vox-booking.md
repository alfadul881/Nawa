# Public-data check: VOX booking page (2026-12-13)

- URL: https://ksa.voxcinemas.com/booking/0107-110629
- Method: one GET with Python urllib, User-Agent `NawaDiag/1.0 (personal assistant; public data check)`, 30 s timeout. robots.txt allows the path.
- Result: **no HTTP response**. TLS connected, but the server sent no status line within 30 s (`TimeoutError: The read operation timed out` in `http.client._read_status`).
- HTML excerpt: none (no body received). No cookies or tokens were captured.
- Seat layout / availability / ticket prices: **not determinable** from this request.
- Not retried (single-fetch check). Contrast: the VOX movie page answers plain requests with server-rendered showtimes (see public-data check of 9bfcbe7); the booking page appears to hold plain clients (likely bot management or a session requirement), so seats/prices still need a browser route.
