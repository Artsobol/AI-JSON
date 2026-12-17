/** Запросы к серверу. Cookie сеанса хранит и отправляет браузер. */
export async function api(path, method = 'GET', body) {
  const options = { method, credentials: 'same-origin' }
  if (body !== undefined) {
    options.headers = { 'Content-Type': 'application/json' }
    options.body = JSON.stringify(body)
  }
  const response = await fetch('/api' + path, options)
  if (response.status === 204) return null
  const result = await response.json().catch(() => ({}))
  if (!response.ok) {
    const error = new Error(typeof result.detail === 'string' ? result.detail : 'Ошибка сервера. Повторите запрос.')
    error.status = response.status
    throw error
  }
  return result
}
