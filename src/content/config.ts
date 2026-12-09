import { defineCollection, z } from 'astro:content';

const posts = defineCollection({
  type: 'content',
  schema: z.object({
    title: z.string(),
    description: z.string(),
    pubDate: z.string().transform((str) => new Date(str)),
    updatedDate: z.string().optional().transform((str) => str ? new Date(str) : undefined),
    tags: z.array(z.string()).default([]),
    author: z.string().default('大湯姆'),
    canonicalURL: z.string().url(),
    ogImage: z.string().optional(),
    readingTime: z.string().optional(),
    draft: z.boolean().default(false),
  }),
});

export const collections = {
  posts,
};
