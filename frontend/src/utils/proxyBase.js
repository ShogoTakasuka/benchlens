/**
 * Map an eLabFTW server URL to the backend proxy base that reaches it.
 *
 * Every profile is reached through the connect-to-any-server proxy
 * (/api/proxy/{encoded_url}) at exactly the URL the profile names. There is
 * deliberately no special case for "localhost": the backend, not the phone,
 * makes the request, so a profile URL is always interpreted from the
 * server's point of view. Used by both the connect screen and the startup
 * restore in App.jsx so that the two always agree.
 */
export function proxyBaseFor(serverUrl) {
  var cleanUrl = (serverUrl || '').trim().replace(/\/(register|login|experiments|index)\.php.*$/, '');
  cleanUrl = cleanUrl.replace(/\/$/, '');
  if (!/^https?:\/\//i.test(cleanUrl)) {
    cleanUrl = 'https://' + cleanUrl;
  }
  return '/api/proxy/' + encodeURIComponent(cleanUrl);
}
