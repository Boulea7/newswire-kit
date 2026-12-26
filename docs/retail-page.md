# 公开电商页解析边界

`newswire.retail_page.parse_public_page` 只解析已经保存的公开 HTML。它可以读取 JSON-LD Product、Open Graph 标题、商品价格和公开库存提示，输出带 SHA 证据 ID 的候选记录。

候选记录的 `price_basis` 固定为 `listing_only`，`delivered_total_fen` 为空，`reads` 为空。会员、优惠券、运费、税费、预售和登录挑战会进入 `reasons`。只有用户授权的两次独立读数才可交给 `newswire.retail.audit` 做到手价审计。

淘宝、天猫、京东、拼多多和抖音电商的页面结构都可能变化。解析失败、缺 SKU、库存未知、验证码或登录墙都要保留为失败状态，不回退到搜索摘要、广告价或猜测的券后价。
