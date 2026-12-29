/**
 * Lightweight zero-dependency WebAuthn (Windows Hello / Passkey) browser helpers.
 */

export function isWebAuthnSupported(): boolean {
  return typeof window !== 'undefined' && !!window.PublicKeyCredential && !!navigator.credentials
}

function base64urlToUint8Array(base64url: string): Uint8Array {
  const pad = '='.repeat((4 - (base64url.length % 4)) % 4)
  const b64 = (base64url + pad).replace(/-/g, '+').replace(/_/g, '/')
  const raw = atob(b64)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

function bufferToBase64url(buf: ArrayBuffer | Uint8Array): string {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf)
  let str = ''
  for (let i = 0; i < bytes.length; i++) str += String.fromCharCode(bytes[i])
  return btoa(str).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

export async function runWebAuthnRegister(optionsJson: any): Promise<any> {
  if (!isWebAuthnSupported()) {
    throw new Error('当前页面不支持 Windows Hello（请通过 localhost 或 HTTPS 域名访问）')
  }
  const publicKey: PublicKeyCredentialCreationOptions = {
    ...optionsJson,
    challenge: base64urlToUint8Array(optionsJson.challenge),
    user: {
      ...optionsJson.user,
      id: base64urlToUint8Array(optionsJson.user.id),
    },
    excludeCredentials: (optionsJson.excludeCredentials || []).map((c: any) => ({
      ...c,
      id: base64urlToUint8Array(c.id),
    })),
  }

  const cred = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential | null
  if (!cred) throw new Error('用户取消了 Windows Hello 绑定')
  const resp = cred.response as AuthenticatorAttestationResponse
  return {
    id: cred.id,
    rawId: bufferToBase64url(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufferToBase64url(resp.clientDataJSON),
      attestationObject: bufferToBase64url(resp.attestationObject),
      transports: typeof resp.getTransports === 'function' ? resp.getTransports() : [],
    },
    clientExtensionResults: cred.getClientExtensionResults(),
  }
}

export async function runWebAuthnLogin(optionsJson: any): Promise<any> {
  if (!isWebAuthnSupported()) {
    throw new Error('当前页面不支持 Windows Hello（请通过 localhost 或 HTTPS 域名访问）')
  }
  const publicKey: PublicKeyCredentialRequestOptions = {
    ...optionsJson,
    challenge: base64urlToUint8Array(optionsJson.challenge),
    allowCredentials: (optionsJson.allowCredentials || []).map((c: any) => ({
      ...c,
      id: base64urlToUint8Array(c.id),
    })),
  }

  const cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential | null
  if (!cred) throw new Error('用户取消了 Windows Hello 验证')
  const resp = cred.response as AuthenticatorAssertionResponse
  return {
    id: cred.id,
    rawId: bufferToBase64url(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufferToBase64url(resp.clientDataJSON),
      authenticatorData: bufferToBase64url(resp.authenticatorData),
      signature: bufferToBase64url(resp.signature),
      userHandle: resp.userHandle ? bufferToBase64url(resp.userHandle) : null,
    },
    clientExtensionResults: cred.getClientExtensionResults(),
  }
}
