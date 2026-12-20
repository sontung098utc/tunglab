-- =============================================================================
-- GUSTONN AI — Content 5.0 Automation Stack
-- PostgreSQL Schema Initialization (Shared Data Contract)
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS n8n;

-- Trigger helper to maintain updated_at timestamps
CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- -----------------------------------------------------------------------------
-- 1. public.content_pipeline
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.content_pipeline (
    id                  BIGSERIAL PRIMARY KEY,
    publish_date        DATE NOT NULL DEFAULT CURRENT_DATE,
    pillar              VARCHAR(32) NOT NULL CHECK (pillar IN ('Trend_5.0', 'AI_Automation', 'Monetization_Case')),
    topic_title         TEXT NOT NULL,
    source_url          TEXT UNIQUE NOT NULL,
    viral_score         SMALLINT NOT NULL DEFAULT 5 CHECK (viral_score BETWEEN 1 AND 10),
    status              VARCHAR(32) NOT NULL DEFAULT 'New' CHECK (
                            status IN (
                                'New',
                                'Scripting',
                                'Rendering',
                                'Pending_Approval',
                                'Approved',
                                'Published',
                                'Rejected'
                            )
                        ),
    hook_3s             TEXT,
    short_script_json   JSONB,
    fb_post_text        TEXT,
    yt_title            TEXT,
    yt_description      TEXT,
    tiktok_caption      TEXT,
    hashtags            TEXT,
    cta_comment         TEXT,
    video_url           TEXT,
    fb_post_id          TEXT,
    yt_video_id         TEXT,
    tiktok_post_id      TEXT,
    views_7d            INTEGER NOT NULL DEFAULT 0,
    retention_3s_pct    NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
    clicks_7d           INTEGER NOT NULL DEFAULT 0,
    notes               TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_content_pipeline_status ON public.content_pipeline (status);
CREATE INDEX IF NOT EXISTS idx_content_pipeline_pillar ON public.content_pipeline (pillar);
CREATE INDEX IF NOT EXISTS idx_content_pipeline_publish_date ON public.content_pipeline (publish_date DESC);

DROP TRIGGER IF EXISTS trg_content_pipeline_updated_at ON public.content_pipeline;
CREATE TRIGGER trg_content_pipeline_updated_at
BEFORE UPDATE ON public.content_pipeline
FOR EACH ROW
EXECUTE FUNCTION public.set_updated_at();

-- -----------------------------------------------------------------------------
-- 2. public.monetization_offers ("Công tắc Chuyển Phễu" 2 Giai đoạn)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.monetization_offers (
    id              BIGSERIAL PRIMARY KEY,
    offer_code      VARCHAR(64) UNIQUE NOT NULL,
    offer_type      VARCHAR(32) NOT NULL CHECK (
                        offer_type IN (
                            'external_affiliate',
                            'tiktok_shop',
                            'lead_magnet',
                            'company_service'
                        )
                    ),
    pillar          VARCHAR(32) NOT NULL CHECK (
                        pillar IN ('Trend_5.0', 'AI_Automation', 'Monetization_Case', 'ALL')
                    ),
    offer_name      TEXT NOT NULL,
    cta_template    TEXT NOT NULL,
    target_url      TEXT NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT FALSE,
    priority        INTEGER NOT NULL DEFAULT 50,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_monetization_offers_active_priority
    ON public.monetization_offers (is_active, pillar, priority DESC);

DROP TRIGGER IF EXISTS trg_monetization_offers_updated_at ON public.monetization_offers;
CREATE TRIGGER trg_monetization_offers_updated_at
BEFORE UPDATE ON public.monetization_offers
FOR EACH ROW
EXECUTE FUNCTION public.set_updated_at();

-- Seed Phase 1 offers (4 active offers, priority 50-80) + Phase 2 master switch (inactive, priority 100)
INSERT INTO public.monetization_offers (
    offer_code, offer_type, pillar, offer_name, cta_template, target_url, is_active, priority
) VALUES
    (
        'AFF_CLOUD_AI_STACK_01',
        'external_affiliate',
        'AI_Automation',
        'Gói VPS & Công cụ AI Automation cho người mới',
        'Comment "AUTO" hoặc bấm link tại đây để nhận bộ tài liệu + ưu đãi công cụ tự động hóa AI từ GUSTONN AI: {{target_url}}',
        'https://gustonn.ai/go/ai-automation-stack',
        TRUE,
        80
    ),
    (
        'TTSHOP_CREATOR_KIT_01',
        'tiktok_shop',
        'Trend_5.0',
        'Bộ Micro & Đèn Studio mini cho Creator Công nghệ 5.0',
        'Bấm ngay giỏ hàng góc trái hoặc truy cập {{target_url}} để sở hữu bộ gear làm video AI chuẩn studio của GUSTONN AI!',
        'https://gustonn.ai/go/tiktok-creator-kit',
        TRUE,
        70
    ),
    (
        'AFF_SAAS_MONETIZE_01',
        'external_affiliate',
        'Monetization_Case',
        'Nền tảng tạo Landing Page & Email Automation kiếm tiền AI',
        'Muốn nhân bản case kiếm tiền này? Nhận bản dùng thử miễn phí + template phễu bán hàng tại: {{target_url}}',
        'https://gustonn.ai/go/monetization-toolkit',
        TRUE,
        65
    ),
    (
        'LEAD_MAGNET_KIT_50',
        'lead_magnet',
        'ALL',
        'Bộ 50 Prompt & Workflow n8n Công nghệ 5.0 miễn phí',
        'Theo dõi GUSTONN AI và comment "AUTO" để nhận miễn phí trọn bộ 50 Workflow AI Automation tại: {{target_url}}',
        'https://gustonn.ai/free-kit-50',
        TRUE,
        50
    ),
    (
        'COMPANY_SERVICE_MAIN_01',
        'company_service',
        'ALL',
        'GUSTONN AI Solutions — Dịch vụ Triển khai Hệ thống AI Automation B2B Trọn gói',
        'Doanh nghiệp muốn tự động hóa Marketing & Bán hàng 24/7? Đăng ký tư vấn 1-1 cùng đội ngũ GUSTONN AI Solutions ngay: {{target_url}}',
        'https://gustonn.ai/solutions',
        FALSE,
        100
    )
ON CONFLICT (offer_code) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 3. public.weekly_optimization_logs
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.weekly_optimization_logs (
    id                          BIGSERIAL PRIMARY KEY,
    week_start                  DATE NOT NULL,
    week_end                    DATE NOT NULL,
    total_published             INTEGER NOT NULL DEFAULT 0,
    total_views_7d              BIGINT NOT NULL DEFAULT 0,
    avg_retention_3s_pct        NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
    total_clicks_7d             INTEGER NOT NULL DEFAULT 0,
    top_pillar                  VARCHAR(32),
    top_performers_json         JSONB NOT NULL DEFAULT '[]'::jsonb,
    ai_analysis_markdown        TEXT,
    next_week_action_plan_json  JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_weekly_optimization_logs_week
    ON public.weekly_optimization_logs (week_start DESC, week_end DESC);
