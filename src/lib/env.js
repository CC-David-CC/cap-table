/**
 * Where the app is running. Inside Puter (env 'app') the platform owns the
 * session, so the app must not offer sign-out.
 * https://docs.puter.com/Utils/env/
 */
export function isPuterApp() {
  return import.meta.env?.PROD || typeof puter !== 'undefined' && puter.env === 'app';
}
