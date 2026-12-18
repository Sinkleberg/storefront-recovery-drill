<?php
// Read-only relay between the isolated fixture's Apache and a host loopback listener.
if (PHP_SAPI !== 'cli' || ! is_file('/tmp/juicer-owned-store')) {
    exit(2);
}
$request = json_decode(stream_get_contents(STDIN), true, 32, JSON_THROW_ON_ERROR);
$path = $request['path'];
$host = $request['host'];
if (! preg_match('~^127\.0\.0\.1:[0-9]{1,5}$~D', $host)
    || ! str_starts_with($path, '/') || str_starts_with($path, '//')
    || preg_match('~[\x00-\x20\x7f]~', $path)
    || ! in_array($request['method'], ['GET', 'HEAD'], true)) {
    exit(2);
}
$response_headers = [];
$curl = curl_init('http://127.0.0.1' . $path);
curl_setopt_array($curl, [
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_HTTPHEADER => ['Host: ' . $host],
    CURLOPT_TIMEOUT => 12,
    CURLOPT_NOBODY => $request['method'] === 'HEAD',
    CURLOPT_HEADERFUNCTION => static function ($curl, $line) use (&$response_headers) {
        $parts = explode(':', $line, 2);
        if (count($parts) === 2) {
            $key = strtolower($parts[0]);
            if (in_array($key, ['content-type', 'location'], true)) {
                $response_headers[$key] = trim($parts[1]);
            }
        }
        return strlen($line);
    },
]);
$body = curl_exec($curl);
if ($body === false || strlen($body) > 3 * 1024 * 1024) {
    exit(2);
}
echo json_encode([
    'code' => curl_getinfo($curl, CURLINFO_RESPONSE_CODE),
    'headers' => $response_headers,
    'body' => base64_encode($body),
], JSON_THROW_ON_ERROR);
