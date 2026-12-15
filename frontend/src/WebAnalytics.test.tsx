import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WebAnalytics } from './WebAnalytics'

vi.mock('@vercel/analytics/react', () => ({
  Analytics: () => <div data-testid="vercel-analytics" />,
}))

describe('WebAnalytics', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('renders nothing by default (flag unset)', async () => {
    vi.stubEnv('VITE_ENABLE_WEB_ANALYTICS', undefined)
    const { container } = render(<WebAnalytics />)
    await Promise.resolve()
    expect(container).toBeEmptyDOMElement()
    expect(screen.queryByTestId('vercel-analytics')).not.toBeInTheDocument()
  })

  it.each(['false', '1', 'TRUE', ''])('stays off for VITE_ENABLE_WEB_ANALYTICS=%j', (value) => {
    vi.stubEnv('VITE_ENABLE_WEB_ANALYTICS', value)
    const { container } = render(<WebAnalytics />)
    expect(container).toBeEmptyDOMElement()
  })

  it('renders the Vercel Analytics component when the flag is "true"', async () => {
    vi.stubEnv('VITE_ENABLE_WEB_ANALYTICS', 'true')
    render(<WebAnalytics />)
    expect(await screen.findByTestId('vercel-analytics')).toBeInTheDocument()
  })
})
