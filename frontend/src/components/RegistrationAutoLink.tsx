import { Form, Switch, Typography } from 'antd'
import { Link } from 'react-router-dom'

export function RegistrationAutoLink() {
  return <Form.Item label="注册后自动提链" extra={<>
    注册成功后，按实际返回的 CS / OAICS 模式生成 UPI 链接；官网提供 CPMT 时自动使用。
    沿用<Link to="/payments" target="_blank" rel="noopener noreferrer">协议支付的出口池</Link>，请先保存配置。
  </>}>
    <Form.Item name="auto_extract_link" valuePropName="checked" initialValue={true} noStyle>
      <Switch checkedChildren="已开启" unCheckedChildren="已关闭" />
    </Form.Item>
    <Typography.Text type="secondary" style={{marginLeft:12}}>自动识别模式</Typography.Text>
  </Form.Item>
}
