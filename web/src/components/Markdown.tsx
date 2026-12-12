import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

/**
 * Agent text and deliverables are untrusted. react-markdown renders raw HTML as plain text (no HTML plugin is
 * installed), and its default URL filter drops javascript: and other unsafe protocols. Links open in a new
 * tab without a referrer or opener.
 */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children: kids }) => (
            <a href={href} target="_blank" rel="noopener noreferrer nofollow">{kids}</a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
}
