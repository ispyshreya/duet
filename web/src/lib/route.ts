import { useEffect, useState } from 'react'

export type Route = { name: 'home' } | { name: 'new' } | { name: 'session'; id: string }

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, '')
  if (path === 'new') return { name: 'new' }
  const match = /^s\/(\d{8}-\d{6}-[0-9a-f]{6})$/.exec(path)
  return match ? { name: 'session', id: match[1] } : { name: 'home' }
}

export const hrefFor = (route: Route): string =>
  route.name === 'new' ? '#/new' : route.name === 'session' ? `#/s/${route.id}` : '#/'

export function navigate(route: Route): void {
  window.location.hash = hrefFor(route)
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.hash))
  useEffect(() => {
    const on = () => setRoute(parseRoute(window.location.hash))
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return route
}
