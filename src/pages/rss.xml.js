import rss from '@astrojs/rss';
import { getCollection } from 'astro:content';

export async function GET(context) {
  const posts = await getCollection('posts');
  return rss({
    title: '大湯姆的量化投資筆記',
    description: '專注於台股、美股量化分析、總經環境評分、波動率建模（GARCH）、槓桿報酬率數學、REY 指標、LASSO ARX-GARCH 預測模型。',
    site: context.site,
    items: posts.map((post) => ({
      title: post.data.title,
      description: post.data.description,
      link: `/posts/${post.id.replace('.md', '')}/`,
      pubDate: post.data.pubDate,
      categories: post.data.tags,
      author: post.data.author,
    })),
    customData: `<language>zh-TW</language>`,
  });
}