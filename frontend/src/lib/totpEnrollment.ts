import { Secret, TOTP } from 'otpauth'

export const TOTP_PERIOD = 30

export function parseTotpEnrollment(value: string) {
  const input = value.trim()
  let rawSecret = input
  let label = ''

  if (/^otpauth:/i.test(input)) {
    let uri: URL
    try {
      uri = new URL(input)
      label = decodeURIComponent(uri.pathname.slice(1))
    } catch {
      throw new Error('无法识别此验证器设置链接')
    }
    if (uri.protocol !== 'otpauth:' || uri.hostname.toLowerCase() !== 'totp') {
      throw new Error('请选择 TOTP 验证器二维码')
    }
    const params = uri.searchParams
    if ((params.get('algorithm') ?? 'SHA1').toUpperCase() !== 'SHA1'
      || (params.get('digits') ?? '6') !== '6'
      || (params.get('period') ?? '30') !== '30') {
      throw new Error('面板支持 SHA1、6 位验证码、30 秒周期的 TOTP')
    }
    const secrets = params.getAll('secret')
    if (secrets.length !== 1) throw new Error('设置链接应包含一个 TOTP 密钥')
    rawSecret = secrets[0]
  }

  const normalized = rawSecret.replace(/\s/g, '').toUpperCase().replace(/=+$/, '')
  if (!/^[A-Z2-7]{16,64}$/.test(normalized) || /^\d+$/.test(normalized)) {
    throw new Error('请输入有效的 Base32 设置密钥或 TOTP 二维码')
  }
  const secret = Secret.fromBase32(normalized)
  if (secret.base32.replace(/=+$/, '') !== normalized) {
    throw new Error('Base32 设置密钥长度或末尾字符有误')
  }
  return { key: normalized, label, generator: new TOTP({ secret, period: TOTP_PERIOD }) }
}

export async function readTotpQr(file: File) {
  if (!file.type.startsWith('image/')) throw new Error('请选择包含验证器二维码的图片')
  const bitmap = await createImageBitmap(file).catch(() => {
    throw new Error('无法读取这张图片')
  })
  try {
    const { default: jsQR } = await import('jsqr')
    const canvas = document.createElement('canvas')
    const scale = Math.min(1, 2400 / Math.max(bitmap.width, bitmap.height))
    canvas.width = Math.max(1, Math.round(bitmap.width * scale))
    canvas.height = Math.max(1, Math.round(bitmap.height * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('当前浏览器无法读取二维码图片')
    context.fillStyle = '#fff'
    context.fillRect(0, 0, canvas.width, canvas.height)
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
    const image = context.getImageData(0, 0, canvas.width, canvas.height)
    const qr = jsQR(image.data, image.width, image.height)
    if (!qr) throw new Error('未识别到二维码，请使用清晰的二维码截图')
    if (!/^otpauth:/i.test(qr.data)) throw new Error('这个二维码不是验证器设置二维码')
    return qr.data
  } finally {
    bitmap.close()
  }
}
