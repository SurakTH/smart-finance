export class LoginError extends Error {
 constructor(message: string, readonly needsCode: boolean) {
  super(message);
 }
}

export async function signInWithPassword(data: {email: string; password: string; code?: string}) {
 const response = await fetch('/api/auth/login', {
  method: 'POST',
  headers: {'Content-Type': 'application/json', 'X-SF-Request': '1'},
  body: JSON.stringify(data),
  cache: 'no-store',
 });
 const result = await response.json().catch(() => ({}));
 if (!response.ok) {
  throw new LoginError(typeof result.detail === 'string' ? result.detail : 'เข้าสู่ระบบไม่สำเร็จ',
   result.code === 'two_factor_required');
 }
 return result as {email: string; name?: string};
}
